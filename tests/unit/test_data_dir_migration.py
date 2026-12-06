"""The default data folder moved from ~/.local/share/verdell-next to ~/.local/share/verdell, once, keeping the data."""

from verdell.cli import migrate_data_dir


def _roots(tmp_path):
    return tmp_path / "verdell", tmp_path / "verdell-next"


def test_old_folder_moves_once_and_leaves_a_link(tmp_path):
    new_root, old_root = _roots(tmp_path)
    (old_root / "app").mkdir(parents=True)
    (old_root / "app" / "verdell.db").write_text("data")

    moved = migrate_data_dir(new_root / "app", new_root=new_root, old_root=old_root)

    assert moved == old_root / "app"
    assert (new_root / "app" / "verdell.db").read_text() == "data"
    assert (old_root / "app").is_symlink() and (old_root / "app" / "verdell.db").read_text() == "data"
    # Running again changes nothing.
    assert migrate_data_dir(new_root / "app", new_root=new_root, old_root=old_root) is None
    assert (new_root / "app" / "verdell.db").read_text() == "data"


def test_existing_new_folder_is_never_overwritten(tmp_path):
    new_root, old_root = _roots(tmp_path)
    (old_root / "app").mkdir(parents=True)
    (old_root / "app" / "verdell.db").write_text("old")
    (new_root / "app").mkdir(parents=True)
    (new_root / "app" / "verdell.db").write_text("new")

    assert migrate_data_dir(new_root / "app", new_root=new_root, old_root=old_root) is None
    assert (new_root / "app" / "verdell.db").read_text() == "new"
    assert (old_root / "app" / "verdell.db").read_text() == "old"


def test_nothing_to_move_and_custom_folders_are_left_alone(tmp_path):
    new_root, old_root = _roots(tmp_path)
    assert migrate_data_dir(new_root / "app", new_root=new_root, old_root=old_root) is None
    assert not (new_root / "app").exists()

    (old_root / "app").mkdir(parents=True)
    custom = tmp_path / "elsewhere" / "app"
    assert migrate_data_dir(custom, new_root=new_root, old_root=old_root) is None
    assert (old_root / "app").is_dir() and not (old_root / "app").is_symlink()
