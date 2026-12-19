"""Real filesystem layout tests with root ownership simulated for unprivileged CI."""
import os
import stat
import sys
from pathlib import Path
from unittest.mock import patch
import pytest
from scripts import vidapp_release_hooks

with patch.dict(sys.modules, {'vidapp_release_hooks': vidapp_release_hooks}):
    from scripts import vidapp_release_preflight as preflight


@pytest.fixture
def tree(tmp_path, monkeypatch):
    original = Path.lstat
    # CI cannot chown. Preserve real permissions below the fixture, but model
    # root-owned protected ancestors (pytest normally creates files under /tmp).
    def root_stat(path):
        data = list(original(path))
        data[4] = 0
        if path in tmp_path.parents:
            data[0] &= ~0o022
        return os.stat_result(data)
    monkeypatch.setattr(Path, 'lstat', root_stat)
    root = tmp_path / 'release'; root.mkdir()
    (root / '.venv' / 'bin').mkdir(parents=True)
    (root / 'app.py').write_text('pass\n')
    return root


def test_protected_nested_tree_and_internal_symlink_pass(tree):
    (tree / 'alias').symlink_to('app.py')
    (tree / 'venv-alias').symlink_to('.venv', target_is_directory=True)
    assert preflight.verify_release_tree(tree) == 5


@pytest.mark.parametrize('mode', [0o666, 0o664])
def test_nested_writable_file_refused(tree, mode):
    nested = tree / '.venv' / 'bin' / 'python'; nested.write_text('fixture')
    nested.chmod(mode)
    with pytest.raises(ValueError, match='unprivileged writes'):
        preflight.verify_release_tree(tree)


def test_nonroot_nested_owner_refused(tree, monkeypatch):
    previous = Path.lstat
    def nonroot(path):
        result = list(previous(path))
        if path == tree / 'app.py': result[4] = 999
        return os.stat_result(result)
    monkeypatch.setattr(Path, 'lstat', nonroot)
    with pytest.raises(ValueError, match='root-owned'):
        preflight.verify_release_tree(tree)


@pytest.mark.parametrize('acl', ['system.posix_acl_access', 'system.posix_acl_default'])
def test_acl_refused_even_with_safe_mode(tree, monkeypatch, acl):
    monkeypatch.setattr(os, 'listxattr', lambda path, **kw: [acl] if path == tree / 'app.py' else [])
    with pytest.raises(ValueError, match='ACL'):
        preflight.verify_release_tree(tree)


def test_acl_inspection_error_fails_closed(tree, monkeypatch):
    def denied(*args, **kwargs): raise PermissionError('fixture')
    monkeypatch.setattr(os, 'listxattr', denied)
    with pytest.raises(PermissionError): preflight.verify_release_tree(tree)


def test_external_directory_link_refused(tree):
    external = tree.parent / 'external'; external.mkdir()
    (tree / 'alias').symlink_to(external)
    with pytest.raises(ValueError, match='escapes'):
        preflight.verify_release_tree(tree)


def test_external_regular_file_link_checks_target(tree):
    binary = tree.parent / 'python'; binary.write_text('fixture'); binary.chmod(0o755)
    (tree / '.venv' / 'bin' / 'python').symlink_to(binary)
    preflight.verify_release_tree(tree)
    binary.chmod(0o777)
    with pytest.raises(ValueError, match='unprivileged writes'):
        preflight.verify_release_tree(tree)


def test_broken_link_and_missing_future_release_refused(tree):
    with pytest.raises(ValueError): preflight.verify_release_tree(tree / 'future')
    (tree / 'broken').symlink_to('missing')
    with pytest.raises(FileNotFoundError): preflight.verify_release_tree(tree)


def test_cycle_refused(tree):
    (tree / 'a').symlink_to('b'); (tree / 'b').symlink_to('a')
    with pytest.raises(ValueError, match='cycle'): preflight.verify_release_tree(tree)


def test_special_file_refused(tree):
    os.mkfifo(tree / 'pipe')
    with pytest.raises(ValueError, match='regular files'): preflight.verify_release_tree(tree)


def test_tree_failure_precedes_systemd_checks(tree):
    releases = tree.parent
    current = releases / 'current'; current.symlink_to(tree)
    candidate = releases / 'candidate'; candidate.mkdir()
    (candidate / 'bad').write_text('fixture'); (candidate / 'bad').chmod(0o666)
    settings = {'current': str(current), 'units': ['vidapp.service']}
    with patch.object(preflight.subprocess, 'run') as run:
        with pytest.raises(ValueError, match='unprivileged writes'):
            preflight.verify(settings, tree, candidate)
        run.assert_not_called()
