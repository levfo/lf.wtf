"""AI Research translations (research-mortal-models). English stays the source of layout and copy.
One JSON per locale (research-mortal-models_<locale>.json) so translators can work in parallel without clobbering each other."""
import json
from pathlib import Path
HERE = Path(__file__).parent
LOCALES = ['de', 'es', 'es-MX', 'fr', 'it', 'ja', 'ko', 'nl', 'pt-BR', 'zh-Hans']
EN = list(json.loads((HERE.parent.parent / 'content/research-mortal-models.json').read_text(encoding='utf-8')))
parts = {loc: json.loads((HERE / f'research-mortal-models_{loc}.json').read_text(encoding='utf-8')) for loc in LOCALES}
KEEP = {
    'lf.wtf', 'Levi Foster', '© Levi Foster',
    'Mistral-Small-3.2-24B', 'Mistral-Small-3.2-24B-Instruct-2506',
    'embodied_01', 'embodied_02', 'embodied_03', 'embodied_04',
    'embodied_05', 'embodied_06', 'embodied_07',
    'Kiro', 'Vex', 'Sable', 'Oryn', 'Noor', 'Lyra',
    'Kael', 'Orin', 'Sera',
    'world.deploy("harvester", """\ndef step(node):\n    nearby = node.nearby_entities()\n    if not nearby:   # Share with others when present else store in memory.\n        node.write_mem(\'flux\', node.harvest())\n""", 10)',
}
T = {en: tuple(parts[loc][en] for loc in LOCALES) for en in EN if en not in KEEP}
