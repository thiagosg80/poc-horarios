from flask import render_template, has_app_context
import jinja2


def write_file(grade_input: dict, resource_name: str) -> None:
    if has_app_context():
        content = render_template('grade.html', grade_input=grade_input)
    else:
        env = jinja2.Environment(loader=jinja2.FileSystemLoader('templates'))
        template = env.get_template('grade.html')
        content = template.render(grade_input=grade_input)

    with open(resource_name, 'w', encoding='utf-8') as file:
        file.write(content)