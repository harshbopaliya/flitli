"""Offline app discovery, conservative voice matching and nonblocking dispatch."""
import pytest
from flitli.screen import open_app, instant, reflex


@pytest.fixture
def index(monkeypatch):
    idx = open_app.Index([
        open_app.App('vscode', 'Code.exe'), open_app.App('excel', 'EXCEL.EXE'),
        open_app.App('notepad', 'notepad.exe'), open_app.App('msoffice', 'winword.exe'),
        open_app.App('chrome', 'chrome.exe'), open_app.App('calculator', 'calc.exe'),
    ])
    monkeypatch.setattr(open_app, '_index', idx)
    return idx


@pytest.mark.parametrize('name,want', [
    ('vs code','vscode'), ('gas code','vscode'), ('bs code','vscode'), ('ves code','vscode'),
    ('વીએસ કોડ','vscode'), ('वीएस कोड','vscode'), ('એક્સેલ','excel'), ('एक्सेल','excel'),
    ('google chrome','chrome'), ('calculator','calculator'),
])
def test_names(index, name, want):
    assert index.resolve(name).name == want


@pytest.mark.parametrize('name', ['file','folder','document','report','it','this','unknown',
                                      'report.xlsx in Excel','Excel and write hello','Downloads folder'])
def test_reject(index, name):
    assert index.resolve(name) is None


def test_ambiguity():
    idx = open_app.Index([open_app.App('editor one','a',('editor',)),
                          open_app.App('editor two','b',('editor',))])
    assert idx.resolve('editor') is None
    assert idx.resolve('editer') is None


@pytest.mark.parametrize('said', ['open Excel', 'VS Code kholi sakho', 'Gas Code kholi shaksho',
    'વીએસ કોડ ખોલી શકો', 'વીએસ કોડ ખોલી આપો', 'Tame VS Code kholi sakho cho?', 'VS Code kholo na',
    'Shu tame mara mate VS Code kholi aapo', 'VS Code khol', 'Shu tame VS Code kholsho?', 'VS Code open karo',
    'મારા માટે VS Code ઓપન કરી આપો', 'can you open VS Code for me please', 'hey Flitli launch Excel', 'वीएस कोड खोल दो', 'Excel khol sakte ho'])
def test_phrases(index, said):
    r = reflex.match(said)
    assert r and r.action == 'open_app'


@pytest.mark.parametrize('said', ['open report.xlsx in Excel','open Excel and write hello',
    'Downloads folder kholo','open chrome website','open this Excel','open unknown',
    'Shu VS Code khuli rahyu che?','start a new report','launch the project'])
def test_tasks(index, said):
    assert reflex.match(said) is None


def test_dispatch(index, monkeypatch):
    ran = []
    monkeypatch.setattr(open_app, 'launch', ran.append)
    assert instant.do('open_app','gas code').ok
    assert [a.name for a in ran] == ['vscode']
    assert not instant.do('open_app').ok
    assert not instant.do('open_app','unknown').ok


def test_launch_injected(index):
    app = index.resolve('excel')
    ran = []
    open_app.launch(app, launcher=ran.append, focus=lambda a: True)
    assert not ran
    open_app.launch(app, launcher=ran.append, focus=lambda a: False)
    assert ran == [app]


def test_discovery(monkeypatch, tmp_path):
    from flitli.hands import apps
    monkeypatch.setattr(open_app.shutil, 'which', lambda name: None)
    monkeypatch.setattr(apps, 'locate', lambda app: 'Code.exe' if app.name == 'vscode' else None)
    monkeypatch.setattr(open_app.sys, 'platform', 'win32')
    for env in ('APPDATA','PROGRAMDATA'):
        root = tmp_path / env
        menu = root / 'Microsoft/Windows/Start Menu/Programs'
        menu.mkdir(parents=True)
        (menu / ('Visual Studio Code.lnk' if env == 'APPDATA' else 'Calculator.lnk')).touch()
        monkeypatch.setenv(env,str(root))
    monkeypatch.setattr(open_app, '_shortcut_targets',
                        lambda links: {str(p): str(p.with_suffix('.exe')) for p in links})
    idx = open_app.build_index()
    assert idx.resolve('vscode').path.endswith('Visual Studio Code.exe')
    assert idx.resolve('calculator')


def test_all_languages_have_open_phrases():
    for data in reflex.phrase_files().values():
        assert data['actions']['open_app']
        assert data['reviewed'] is False


@pytest.mark.parametrize('names', [
    ('नोटपैड', 'क्रोम', 'एक्सेल', 'कैलकुलेटर'),
    ('નોટપેડ', 'ક્રોમ', 'એક્સેલ', 'કેલ્ક્યુલેટર'),
    ('নোটপ্যাড', 'ক্রোম', 'এক্সেল', 'ক্যালকুলেটর'),
    ('நோட்பேட்', 'குரோம்', 'எக்செல்', 'கால்குலேட்டர்'),
    ('నోట్‌ప్యాడ్', 'క్రోమ్', 'ఎక్సెల్', 'కాలిక్యులేటర్'),
])
def test_indic_transliteration(index, names, monkeypatch):
    monkeypatch.setattr(open_app, 'ALIASES', {})
    index = open_app.Index(index.apps)
    # No native Notepad aliases: these must use the shared block rules.
    for name, expected in zip(names, ('notepad', 'chrome', 'excel', 'calculator')):
        app = index.resolve(name)
        assert app is not None, (name, open_app._phonetic(name))
        assert app.name == expected


@pytest.mark.parametrize('said,target', [
    ('વીએસ કોડ ખોલી શકશો?', 'vscode'), ('ગેસ કોડ ખોલી આપો', 'vscode'),
    ('नोटपैड खोलो', 'notepad'), ('open the calculator please', 'calculator'),
    ('tame vs code kholi sakho', 'vscode'), ('શું તમે એક્સેલ ખોલી શકો છો', 'excel'),
    ('आप नोटपैड खोल दीजिए', 'notepad'), ('नोटपैड खोल सकते हैं', 'notepad'),
    ('open notepad', 'notepad'),
])
def test_polite_open(index, said, target):
    result = reflex.match(said)
    assert result and result.action == 'open_app' and result.target == target


@pytest.mark.parametrize('said', [
    'Gas Code', 'open report.xlsx in Excel', 'open Excel and write hello',
    'Downloads folder kholo', 'open the file', 'open it', 'open my resume',
    'open google.com', 'open settings and turn on wifi', 'excel file kholo',
    'open the door', 'open bank statement', 'open gas bill',
    'open good code', 'notepad kholo aur likho namaste',
    'please open Excel and please write hello',
])
def test_open_rejects_tasks(index, said):
    assert reflex.match(said) is None


def test_open_a_new_tab_is_the_new_tab_key_not_an_app(index):
    result = reflex.match('open a new tab')
    assert result and result.action == 'new_tab' and not result.target


def test_display_names(index, monkeypatch):
    monkeypatch.setattr(open_app, 'launch', lambda app: None)
    assert instant.do('open_app', 'vscode').said == 'Opened VS Code'
    assert instant.do('open_app', 'msoffice').said == 'Opened Microsoft Word'
    assert instant.plan('open_app', 'vscode', None)[1] == 'Opened VS Code'


def test_cold_resolve_does_not_build_or_wait(monkeypatch):
    monkeypatch.setattr(open_app, '_index', None)
    monkeypatch.setattr(open_app, '_building', False)
    monkeypatch.setattr(open_app, 'warm_up', lambda: pytest.fail('explicit warm up only'))
    monkeypatch.setattr(open_app._ready, 'wait', lambda *args: pytest.fail('no build to wait for'))
    assert open_app.resolve('notepad') is None


def test_resolve_waits_for_running_build(monkeypatch, index):
    monkeypatch.setattr(open_app, '_index', None)
    monkeypatch.setattr(open_app, '_building', True)
    waited = []
    def ready(timeout):
        waited.append(timeout)
        monkeypatch.setattr(open_app, '_index', index)
    monkeypatch.setattr(open_app._ready, 'wait', ready)
    assert open_app.resolve('notepad').name == 'notepad'
    assert waited == [1.5]


def test_resolve_build_timeout(monkeypatch):
    monkeypatch.setattr(open_app, '_index', None)
    monkeypatch.setattr(open_app, '_building', True)
    monkeypatch.setattr(open_app._ready, 'wait', lambda timeout: False)
    assert open_app.resolve('notepad') is None


def test_open_patterns_are_cached():
    assert reflex._open_patterns() is reflex._open_patterns()


def test_path_alias_discovery(monkeypatch):
    from flitli.hands import apps
    monkeypatch.setattr(apps, 'locate', lambda app: None)
    monkeypatch.setattr(open_app.shutil, 'which', lambda name: 'calc.exe' if name == 'calc' else None)
    monkeypatch.setattr(open_app, '_shortcut_targets', lambda links: {})
    assert open_app.build_index().resolve('calculator').path == 'calc.exe'


def test_maker_prefix_end_marks_and_everyday_openers(monkeypatch):
    from flitli.screen import open_app, reflex

    index = open_app.Index([open_app.App("Microsoft Edge", "edge.exe"), open_app.App("excel", "excel.exe")])
    monkeypatch.setattr(open_app, "_index", index)
    for said, target in {"open edge": "Microsoft Edge", "excel खोल दो\u0964": "excel", "bhai excel khol do": "excel",
                         "mane excel kholi aapo": "excel", "excel ತೆರೆ": "excel"}.items():
        found = reflex.match(said)
        assert found is not None and found.target == target, said
