"""Check audit links, IDs, evidence locations and basic Mermaid structure."""
import re
from pathlib import Path

root = Path(__file__).resolve().parents[3]
audit = root / 'docs/audit'
names = ['WEBSITE_PROJECT_AUDIT.md', 'IMPLEMENTATION_PLAN.md',
         'QA_TEST_PLAN.md', 'SECURITY_REVIEW.md']
texts = {name: (audit / name).read_text(encoding='utf-8') for name in names}
errors = []
main = texts[names[0]]
findings = re.findall(r'^### \[([A-Z]+-\d{3})\]', main, re.M)
assert len(findings) == len(set(findings)) == 16
tasks = re.findall(r'^### \[(P\d-\d{3})\]', texts[names[1]], re.M)
assert len(tasks) == len(set(tasks)) == 18
cases = re.findall(r'^### (QA-\d{2}) ', texts[names[2]], re.M)
assert len(cases) == len(set(cases)) == 16
for finding in findings:
    if finding not in texts[names[1]]:
        errors.append(f'No task mapping for {finding}')
for name, content in texts.items():
    if content.count('```') % 2:
        errors.append(f'Unbalanced fences: {name}')
    for target in re.findall(r'\]\(([^)]+)\)', content):
        if target.startswith('https://'):
            continue
        file, _, anchor = target.partition('#')
        resolved = audit / file if file else audit / name
        if not resolved.exists():
            errors.append(f'Broken link: {name}: {target}')
        if anchor and resolved.exists():
            headings = re.findall(r'^#+ (.*)$', resolved.read_text(encoding='utf-8'), re.M)
            slugs = [re.sub(r'[^\w\- ]', '', h.lower()).replace(' ', '-') for h in headings]
            if anchor not in slugs:
                errors.append(f'Broken anchor: {name}: {target}')
    for match in re.findall(r'`((?:backend/|frontend/|deploy/)[^`\n]+)`', content):
        path = match.split(':')[0].rstrip('/')
        if path == 'backend/pyproject.toml':
            assert 'no `backend/pyproject.toml` exists' in content
            continue  # Explicitly documented absent discovery target.
        if ' ' in path or '*' in path:
            continue
        if not (root / path).exists():
            errors.append(f'Unknown source path: {name}: {path}')
diagram = main.split('```mermaid\n')[1].split('```')[0]
assert diagram.startswith('flowchart LR\n')
assert diagram.count('[') == diagram.count(']')
assert all('-->' in line for line in diagram.splitlines()[1:] if line.strip())
assert not errors, '\n'.join(errors)
print('PASS: four deliverables; 16 unique findings; 18 unique tasks; 16 QA cases.')
print('PASS: local links/anchors, source paths, finding-to-task mappings and fences.')
print('PASS: Mermaid basic graph structure; visual renderer not executed.')
for name, content in texts.items():
    print(f'{name}: {len(content.splitlines())} lines')
