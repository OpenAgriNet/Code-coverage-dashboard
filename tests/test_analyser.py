import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
os.chdir(os.path.join(os.path.dirname(__file__), '..'))
from stackinfo.sources import analyser as a, composevars, files

def test_summarize_sorts_languages_and_dedupes_dependencies():
    raw = {'languages': {'YAML': 5, 'Go': 30, 'Markdown': 5}, 'techs': ['redis', 'golang', 'redis'],
           'dependencies': [['golang', 'github.com/b/x', 'v1.0.0'], ['docker', 'redis', 'alpine'], ['golang', 'github.com/b/x', 'v1.0.0']]}
    got = a.summarize(raw)
    assert got['languages'] == [('Go', 30), ('Markdown', 5), ('YAML', 5)]
    assert got['techs'] == ['golang', 'redis']
    assert got['dependencies'] == [['docker', 'redis', 'alpine'], ['golang', 'github.com/b/x', 'v1.0.0']]

def test_analyse_hides_tokens_from_git_and_npx(monkeypatch):
    for k in ('GH_TOKEN', 'DPG_PROJECT_TOKEN', 'CODECOV_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL'):
        monkeypatch.setenv(k, 'secret')
    envs = []
    def fake_run(cmd, **kw):
        envs.append(kw['env'])
        if cmd[0] == 'npx':
            open(os.path.join(kw['cwd'], 'out.json'), 'w').write('{}')
    monkeypatch.setattr(a.subprocess, 'run', fake_run)
    a.analyse('na', 'development')
    assert len(envs) == 2
    for env in envs:
        assert 'secret' not in env.values() and env['npm_config_ignore_scripts'] == 'true' and 'PATH' in env

def test_summarize_skips_malformed_dependency_entries():
    raw = {'dependencies': [['npm', 'a', '1'], ['npm', 'broken'], None, 'x', ['npm', 'b', '2', 'extra']]}
    assert a.summarize(raw)['dependencies'] == [['npm', 'a', '1']]

STACK = {'ignore_languages': ['Markdown', 'yaml', 'JSON'], 'ignore_techs': ['github', 'Docker', 'python'], 'max_languages': 2, 'min_share': 0.1, 'max_techs': 3}

def test_main_stack_drops_markup_and_tooling_and_keeps_the_biggest_few():
    raw = {'languages': {'Python': 171, 'Markdown': 57, 'YAML': 23, 'JSON': 9, 'Go': 30, 'Shell': 2}, 'techs': ['github', 'docker', 'python', 'redis', 'fastapi', 'qdrant', 'zipkin']}
    got = a.summarize(raw, STACK)
    assert got['languages'] == [('Python', 171), ('Go', 30)]   # Shell (2 files) is under the minimum share
    assert got['techs'] == ['fastapi', 'qdrant', 'redis']   # sorted, ignored ones gone (compared ignoring case), capped at 3

def test_without_stack_settings_nothing_is_dropped():
    got = a.summarize({'languages': {'Markdown': 5, 'Go': 9}, 'techs': ['github']})
    assert got['languages'] == [('Go', 9), ('Markdown', 5)] and got['techs'] == ['github']

def test_a_repo_with_only_docs_has_an_empty_main_stack():
    assert a.summarize({'languages': {'Markdown': 1}, 'techs': []}, STACK)['languages'] == []

def test_stray_files_below_the_minimum_share_are_not_main_stack():
    raw = {'languages': {'Go': 310, 'AMPL': 1, 'JSONiq': 1, 'Markdown': 99}, 'techs': []}
    assert a.summarize(raw, STACK)['languages'] == [('Go', 310)]   # AMPL is a go.mod; Markdown is ignored and does not count toward the share

def test_share_is_of_the_remaining_code_files_and_the_boundary_counts():
    assert a.summarize({'languages': {'Python': 90, 'Go': 10}, 'techs': []}, STACK)['languages'] == [('Python', 90), ('Go', 10)]
    assert a.summarize({'languages': {'Python': 91, 'Go': 9}, 'techs': []}, STACK)['languages'] == [('Python', 91)]
    assert a.summarize({'languages': {'Python': 91, 'Go': 9}, 'techs': []}, {**STACK, 'min_share': 0})['languages'] == [('Python', 91), ('Go', 9)]


def test_clone_errors_are_explained():
    assert a.clone_error("fatal: could not read Username for 'https://github.com': terminal prompts disabled", 'main').startswith('private repository: not analysed')
    assert a.clone_error('warning: x\nfatal: Remote branch main not found in upstream origin\n', 'main') == 'branch main does not exist (an empty repository has no branches)'
    assert a.clone_error('fatal: unable to access: Could not resolve host\n', 'dev') == 'could not clone: fatal: unable to access: Could not resolve host'
    assert a.clone_error('', 'dev') == 'could not clone: git failed'

def test_analyse_reports_a_failed_clone_readably(monkeypatch):
    def fake_run(cmd, **kw):
        raise a.subprocess.CalledProcessError(128, cmd, stderr=b"fatal: could not read Username for 'https://github.com': terminal prompts disabled")
    monkeypatch.setattr(a.subprocess, 'run', fake_run)
    monkeypatch.delenv('GH_TOKEN', raising=False)
    import pytest
    with pytest.raises(RuntimeError, match='^private repository: not analysed'):
        a.analyse('infra-automation', 'main')

def _tree(tmp_path, files):
    for name, text in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return str(tmp_path)

def test_image_tag_from_compose_default(tmp_path):
    src = _tree(tmp_path, {'docker-compose.yml': 'services:\n  db:\n    image: docker.io/postgres:${POSTGRES_VERSION:-17}\n'})
    raw = {'dependencies': [['docker', 'docker.io/postgres', '${POSTGRES_VERSION'], ['docker', 'redis', 'latest']]}
    assert composevars.resolve_image_versions(raw, src)['dependencies'] == [['docker', 'docker.io/postgres', '17'], ['docker', 'redis', 'latest']]

def test_image_tag_from_env_example_when_compose_has_no_default(tmp_path):
    src = _tree(tmp_path, {'quick-start/docker-compose.yml': 'image: ghcr.io/x/core:${REGISTRY_IMAGE_TAG}\n',
                           'quick-start/.env.example': '# tags\nREGISTRY_IMAGE_TAG=v2.0.0\n'})
    raw = {'dependencies': [['docker', 'ghcr.io/x/core', '${REGISTRY_IMAGE_TAG}']]}
    assert composevars.resolve_image_versions(raw, src)['dependencies'][0][2] == 'v2.0.0'

def test_image_tag_nobody_defines_is_left_alone(tmp_path):
    src = _tree(tmp_path, {'node_modules/x/.env': 'TAG=9\n', 'compose.yaml': 'image: app:${TAG}\n'})
    raw = {'dependencies': [['docker', 'app', '${TAG}'], ['npm', 'left', '${TAG}']]}
    assert composevars.resolve_image_versions(raw, src)['dependencies'] == [['docker', 'app', '${TAG}'], ['npm', 'left', '${TAG}']]

def test_symlinked_env_file_is_not_read(tmp_path):
    secret = tmp_path / 'outside.env'
    secret.write_text('TAG=leaked-secret\n')
    src = _tree(tmp_path / 'repo', {'compose.yaml': 'image: app:${TAG}\n'})
    os.symlink(secret, os.path.join(src, '.env'))
    raw = {'dependencies': [['docker', 'app', '${TAG}']]}
    assert composevars.resolve_image_versions(raw, src)['dependencies'][0][2] == '${TAG}'

def test_oversized_env_file_is_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(files, 'MAX_TEXT_BYTES', 10)
    src = _tree(tmp_path, {'compose.yaml': 'image: app:${TAG}\n', '.env': 'TAG=1.2.3\n# padding padding\n'})
    raw = {'dependencies': [['docker', 'app', '${TAG}']]}
    assert composevars.resolve_image_versions(raw, src)['dependencies'][0][2] == '${TAG}'

def test_terraform_resource_types_are_not_dependencies():
    raw = {'dependencies': [['terraform', 'registry.opentofu.org/hashicorp/aws', '6.62.0'], ['terraform.resource', 'aws_s3_bucket', 'unknown']]}
    assert a.summarize(raw)['dependencies'] == [['terraform', 'registry.opentofu.org/hashicorp/aws', '6.62.0']]

AUTH_FAIL = b"fatal: could not read Username for 'https://github.com': terminal prompts disabled"

def _record_runs(monkeypatch, fail_first=True, fail_second=False):
    calls = []
    def fake_run(cmd, **kw):
        calls.append((cmd, kw.get('env') or {}))
        if cmd[0] == 'git' and ((len(calls) == 1 and fail_first) or (len(calls) == 2 and fail_second)):
            raise a.subprocess.CalledProcessError(128, cmd, stderr=AUTH_FAIL)
    monkeypatch.setattr(a.subprocess, 'run', fake_run)
    return calls

def test_public_repo_is_cloned_without_a_token(monkeypatch, tmp_path):
    monkeypatch.setenv('GH_TOKEN', 'secret-token')
    calls = _record_runs(monkeypatch, fail_first=False)
    a.clone('x', 'main', str(tmp_path / 'src'), a.child_env())
    assert len(calls) == 1 and not any('secret' in v for v in calls[0][1].values())

def test_private_repo_is_retried_with_the_token_only_for_git(monkeypatch, tmp_path):
    monkeypatch.setenv('GH_TOKEN', 'secret-token')
    calls = _record_runs(monkeypatch)
    a.clone('x', 'main', str(tmp_path / 'src'), a.child_env())
    (cmd1, env1), (cmd2, env2) = calls
    assert cmd1 == cmd2 and not any('secret-token' in c for c in cmd2)   # not on the command line
    assert 'GIT_CONFIG_VALUE_0' not in env1 and 'GH_TOKEN' not in env2
    assert env2['GIT_CONFIG_KEY_0'] == 'http.https://github.com/.extraheader'
    assert a.base64.b64decode(env2['GIT_CONFIG_VALUE_0'].split()[-1]) == b'x-access-token:secret-token'

def test_token_never_reaches_npx(monkeypatch):
    monkeypatch.setenv('GH_TOKEN', 'secret-token')
    calls = _record_runs(monkeypatch)
    try: a.analyse('x', 'main')
    except Exception: pass   # the fake npx writes no output file
    npx = [env for cmd, env in calls if cmd[0] == 'npx']
    assert npx and not any('GIT_CONFIG' in k or 'secret' in v for env in npx for k, v in env.items())

def test_private_repo_the_token_cannot_reach_is_explained(monkeypatch, tmp_path):
    monkeypatch.setenv('GH_TOKEN', 'secret-token')
    _record_runs(monkeypatch, fail_second=True)
    import pytest
    with pytest.raises(RuntimeError, match='^private repository: not analysed'):
        a.clone('x', 'main', str(tmp_path / 'src'), a.child_env())
