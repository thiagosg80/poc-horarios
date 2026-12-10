from typing import List, Union
from ortools.sat.python import cp_model

from function.get_dias_da_semana import get_dias_da_semana
from professor.model.professor import Professor
from turma.function.get_cell import get_cell
from turma.function.get_periodos_ordens import get_periodos_ordens


def get_combined_grades(
    professores_or_grades: Union[List[Professor], List[dict]],
    turnos_as_string: set,
    turmas_map: dict,
    max_time_in_seconds: float = 10.0
) -> dict:
    """
    Gera a grade combinada de horários para os turnos informados utilizando Pesquisa Operacional
    (Google OR-Tools CP-SAT).
    
    A formulação direta expressa todas as restrições pedagógicas e operacionais:
    1. Carga horária semanal por disciplina/turma.
    2. Sem conflito de turma (no máximo 1 professor por sala em cada dia/período).
    3. Sem conflito de professor (o professor leciona em no máximo 1 turma por período).
    4. Respeito à disponibilidade máxima diária por turno informada para o professor.
    5. Aulas consecutivas na mesma turma e dia (sem intermitência / sem buracos).
    6. Limite máximo de períodos consecutivos por dia/turma.
    7. Limite mínimo de períodos consecutivos quando alocado.
    8. Otimização suave: minimização de janelas ociosas para os professores.
    """
    if not professores_or_grades:
        return {turno: [] for turno in turnos_as_string}

    # Suporte tanto a List[Professor] (novo método direto) quanto ao formato legado List[dict]
    if isinstance(professores_or_grades[0], dict) and 'grades' in professores_or_grades[0]:
        return __legacy_get_combined_grades(professores_or_grades, turnos_as_string, turmas_map)

    professores: List[Professor] = professores_or_grades
    dias_da_semana: List[str] = get_dias_da_semana()
    periodos_ordens: List[int] = get_periodos_ordens()
    combined_grades_result: dict = {}

    for turno in turnos_as_string:
        print(f"--- Iniciando otimização (CP-SAT) para o turno: {turno} ---")

        turmas_by_turno = [t_id for t_id, turma in turmas_map.items() if turma.turno == turno]
        if not turmas_by_turno:
            combined_grades_result[turno] = []
            continue

        professores_in_turno = [
            p for p in professores
            if any(a.turma in turmas_by_turno for a in p.aulas)
        ]

        if not professores_in_turno:
            # Nenhuma aula para este turno; cria grade com células vazias
            empty_grade = __build_empty_grade(turmas_by_turno, dias_da_semana, periodos_ordens)
            combined_grades_result[turno] = [empty_grade]
            continue

        model = cp_model.CpModel()
        X = {}

        # 1. Variáveis de decisão: X[p_idx, t_id, dia, p] in {0, 1}
        for p_idx, prof in enumerate(professores_in_turno):
            disp_map = {d.dia: d.quantidade_de_periodos for d in prof.disponibilidades if d.turno == turno}
            for aula in prof.aulas:
                t_id = aula.turma
                if t_id not in turmas_by_turno:
                    continue
                for dia in dias_da_semana:
                    max_avail = disp_map.get(dia, 0)
                    for p in periodos_ordens:
                        if max_avail > 0:
                            X[p_idx, t_id, dia, p] = model.NewBoolVar(f"x_{p_idx}_{t_id}_{dia}_{p}")
                        else:
                            X[p_idx, t_id, dia, p] = model.NewConstant(0)

        # 2. Carga horária semanal por disciplina/turma
        for p_idx, prof in enumerate(professores_in_turno):
            for aula in prof.aulas:
                t_id = aula.turma
                if t_id not in turmas_by_turno:
                    continue
                req_periods = turmas_map[t_id].disciplina_map[aula.disciplina].quantidade_periodos
                vars_for_aula = [X[p_idx, t_id, dia, p] for dia in dias_da_semana for p in periodos_ordens]
                model.Add(sum(vars_for_aula) == req_periods)

        # 3. Restrição de Turma: No máximo 1 professor em cada sala no mesmo (dia, período)
        for t_id in turmas_by_turno:
            for dia in dias_da_semana:
                for p in periodos_ordens:
                    vars_in_cell = [
                        X[p_idx, t_id, dia, p]
                        for p_idx in range(len(professores_in_turno))
                        if (p_idx, t_id, dia, p) in X
                    ]
                    model.Add(sum(vars_in_cell) <= 1)

        # 4. Restrição de Professor: No máximo 1 turma por período no turno & Mapeamento de Ocupação
        gap_penalties = []
        n_periods = len(periodos_ordens)

        for p_idx, prof in enumerate(professores_in_turno):
            for dia in dias_da_semana:
                p_busy = []
                for p in periodos_ordens:
                    vars_prof = [
                        X[p_idx, aula.turma, dia, p]
                        for aula in prof.aulas
                        if aula.turma in turmas_by_turno
                    ]
                    if vars_prof:
                        model.Add(sum(vars_prof) <= 1)
                        busy = model.NewBoolVar(f"busy_{p_idx}_{dia}_{p}")
                        model.Add(busy == sum(vars_prof))
                        p_busy.append(busy)
                    else:
                        p_busy.append(model.NewConstant(0))

                # Penalizar janelas ociosas entre aulas do professor no dia
                for i in range(n_periods):
                    for j in range(i + 2, n_periods):
                        for k in range(i + 1, j):
                            gap = model.NewBoolVar(f"gap_{p_idx}_{dia}_{i}_{k}_{j}")
                            model.Add(gap >= p_busy[i] + p_busy[j] - p_busy[k] - 1)
                            gap_penalties.append(gap)

        # 5. Restrição de Disponibilidade Diária do Professor
        for p_idx, prof in enumerate(professores_in_turno):
            disp_map = {d.dia: d.quantidade_de_periodos for d in prof.disponibilidades if d.turno == turno}
            for dia in dias_da_semana:
                limit = disp_map.get(dia, 0)
                day_vars = [
                    X[p_idx, aula.turma, dia, p]
                    for aula in prof.aulas
                    if aula.turma in turmas_by_turno
                    for p in periodos_ordens
                ]
                model.Add(sum(day_vars) <= limit)

        # 6. Consecutividade, Ausência de Buracos e Limites Diários por Turma
        for p_idx, prof in enumerate(professores_in_turno):
            for aula in prof.aulas:
                t_id = aula.turma
                if t_id not in turmas_by_turno:
                    continue
                max_c = aula.quantidade_maxima_periodos_consecutivos
                min_c = aula.quantidade_minima_periodos_consecutivos
                req = turmas_map[t_id].disciplina_map[aula.disciplina].quantidade_periodos

                for dia in dias_da_semana:
                    day_p = [X[p_idx, t_id, dia, p] for p in periodos_ordens]

                    # Limite máximo de períodos da disciplina nesta turma no dia
                    model.Add(sum(day_p) <= max_c)

                    # Garantir contiguidade (sem buracos: se alocou i e j, todo k entre eles é 1)
                    for i in range(n_periods):
                        for j in range(i + 2, n_periods):
                            for k in range(i + 1, j):
                                model.Add(day_p[i] + day_p[j] - day_p[k] <= 1)

                    # Limite mínimo de períodos consecutivos quando houver aula
                    eff_min = min(min_c, req)
                    if eff_min > 1:
                        is_active = model.NewBoolVar(f"act_{p_idx}_{t_id}_{dia}")
                        model.Add(sum(day_p) >= eff_min).OnlyEnforceIf(is_active)
                        model.Add(sum(day_p) == 0).OnlyEnforceIf(is_active.Not())

        # 7. Preferência Suave: Disciplinas com 2 períodos semanais juntos no mesmo dia (com prioridade máxima para EF)
        split_penalties = []
        for p_idx, prof in enumerate(professores_in_turno):
            for aula in prof.aulas:
                t_id = aula.turma
                if t_id not in turmas_by_turno:
                    continue
                req = turmas_map[t_id].disciplina_map[aula.disciplina].quantidade_periodos
                if req == 2:
                    # Se os 2 períodos ficarem juntos, exatamente 1 dia terá 2 períodos alocados
                    has_2_days = []
                    for dia in dias_da_semana:
                        day_p = [X[p_idx, t_id, dia, p] for p in periodos_ordens]
                        h2 = model.NewBoolVar(f"h2_{p_idx}_{t_id}_{dia}")
                        model.Add(sum(day_p) == 2).OnlyEnforceIf(h2)
                        model.Add(sum(day_p) <= 1).OnlyEnforceIf(h2.Not())
                        has_2_days.append(h2)

                    is_split = model.NewBoolVar(f"split_{p_idx}_{t_id}")
                    model.Add(sum(has_2_days) + is_split == 1)

                    # Prioridade muito mais alta para Educação Física ('ef')
                    weight = 100 if aula.disciplina == 'ef' else 20
                    split_penalties.append(weight * is_split)

        # Função Objetivo Suave: Minimizar divisões de 2 períodos e janelas ociosas para professores
        objective_terms = gap_penalties + split_penalties
        if objective_terms:
            model.Minimize(sum(objective_terms))

        # 8. Resolução do modelo
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = max_time_in_seconds
        solver.parameters.num_workers = 4
        status = solver.Solve(model)

        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            print(f"Solução encontrada para o turno {turno} ({solver.StatusName(status)}).")
            final_combined_grade = {}
            for dia in dias_da_semana:
                final_combined_grade[dia] = {}
                for turma_id in turmas_by_turno:
                    final_combined_grade[dia][turma_id] = {'cells': []}
                    for p in periodos_ordens:
                        cell = get_cell(dia, turma_id, p)
                        for p_idx, prof in enumerate(professores_in_turno):
                            if (p_idx, turma_id, dia, p) in X and solver.Value(X[p_idx, turma_id, dia, p]) == 1:
                                cell['allocated'] = f"{prof.nome} - {prof.disciplina}"
                                break
                        final_combined_grade[dia][turma_id]['cells'].append(cell)

            combined_grades_result[turno] = [final_combined_grade]
        else:
            print(f"Nenhuma solução viável foi encontrada para o turno {turno}. Status: {solver.StatusName(status)}")
            combined_grades_result[turno] = []

    return combined_grades_result


def __build_empty_grade(turmas_by_turno: List[str], dias_da_semana: List[str], periodos_ordens: List[int]) -> dict:
    empty_grade = {}
    for dia in dias_da_semana:
        empty_grade[dia] = {}
        for turma_id in turmas_by_turno:
            empty_grade[dia][turma_id] = {'cells': [get_cell(dia, turma_id, p) for p in periodos_ordens]}
    return empty_grade


def __legacy_get_combined_grades(grades_by_professor: List[dict], turnos_as_string: set, turmas_map: dict) -> dict:
    """Implementação legada mantida para retrocompatibilidade."""
    import copy
    import random
    from model.cell import Cell

    dias_da_semana: List[str] = get_dias_da_semana()
    periodos_ordens: List[int] = get_periodos_ordens()
    combined_grades_result: dict = {}

    for turno in turnos_as_string:
        original_professors_in_turno = []
        for grade_professor in grades_by_professor:
            if turno in grade_professor['grades'] and grade_professor['grades'][turno]:
                original_professors_in_turno.append({
                    'professor_nome': grade_professor['professor_nome'],
                    'grades': grade_professor['grades'][turno]
                })

        if not original_professors_in_turno:
            continue

        MAX_ATTEMPTS = 5
        MAX_GRADES_PER_PROFESSOR = 1000
        solution_found = False
        solver = None
        status = None
        choices = {}
        professors_for_solution = None

        for attempt in range(MAX_ATTEMPTS):
            professors_in_attempt = copy.deepcopy(original_professors_in_turno)
            random.seed(42 + attempt)
            for prof_data in professors_in_attempt:
                num_grades = len(prof_data['grades'])
                if num_grades > MAX_GRADES_PER_PROFESSOR:
                    prof_data['grades'] = random.sample(prof_data['grades'], MAX_GRADES_PER_PROFESSOR)

            model = cp_model.CpModel()
            choices = {}
            for i, prof_data in enumerate(professors_in_attempt):
                for j in range(len(prof_data['grades'])):
                    choices[(i, j)] = model.NewBoolVar(f"choice_{i}_{j}")

            for i, prof_data in enumerate(professors_in_attempt):
                model.AddExactlyOne([choices[(i, j)] for j in range(len(prof_data['grades']))])

            turmas_by_turno = [x for x in turmas_map if turmas_map.get(x).turno == turno]
            for dia in dias_da_semana:
                for turma_id in turmas_by_turno:
                    for per_ordem in periodos_ordens:
                        slot_allocators = []
                        for i, prof_data in enumerate(professors_in_attempt):
                            for j, grade in enumerate(prof_data['grades']):
                                cell = __get_legacy_cell(grade, dia, turma_id, per_ordem)
                                if isinstance(cell, dict) and cell['allocated'] or isinstance(cell, Cell) and cell.allocation:
                                    slot_allocators.append(choices[(i, j)])
                        if len(slot_allocators) > 1:
                            model.AddAtMostOne(slot_allocators)

            solver = cp_model.CpSolver()
            status = solver.Solve(model)

            if status == cp_model.OPTIMAL or status == cp_model.FEASIBLE:
                solution_found = True
                professors_for_solution = professors_in_attempt
                break

        if solution_found:
            chosen_grades = []
            for i, prof_data in enumerate(professors_for_solution):
                for j, grade in enumerate(prof_data['grades']):
                    if solver.Value(choices[(i, j)]) == 1:
                        chosen_grades.append(grade)
                        break

            final_combined_grade = {}
            turmas_by_turno = [x for x in turmas_map if turmas_map.get(x).turno == turno]
            for dia in dias_da_semana:
                final_combined_grade[dia] = {}
                for turma_id in turmas_by_turno:
                    final_combined_grade[dia][turma_id] = {'cells': []}
                    for per_ordem in periodos_ordens:
                        final_cell = get_cell(dia, turma_id, per_ordem)
                        for grade in chosen_grades:
                            cell = __get_legacy_cell(grade, dia, turma_id, per_ordem)
                            if isinstance(cell, dict) and cell['allocated'] or isinstance(cell, Cell) and cell.allocation:
                                final_cell = cell
                                break
                        final_combined_grade[dia][turma_id]['cells'].append(final_cell)

            combined_grades_result[turno] = [final_combined_grade]
        else:
            combined_grades_result[turno] = []

    return combined_grades_result


def __get_legacy_cell(container, dia_da_semana, turma_by_turno, periodo_ordem) -> dict:
    if dia_da_semana in container:
        dia = container[dia_da_semana]
        if turma_by_turno in dia:
            return list([x for x in dia[turma_by_turno].cells if x.position == periodo_ordem])[0]

    return get_cell(dia_da_semana, turma_by_turno, periodo_ordem)