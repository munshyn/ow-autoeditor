"""The download must not contain the folder it was built in (numba's cache files hold full paths)."""
import pytest

pytest.importorskip("PyInstaller")
from build_exe import hide_build_folder  # noqa: E402


def test_the_build_folder_is_replaced_everywhere_without_changing_sizes(tmp_path):
    root = r"E:\Someone\My-App"
    d = tmp_path / "pkg"
    d.mkdir()
    a = rb"at E:\Someone\My-App\.venv\x.py | e:\someone\my-app | 'E:\\Someone\\My-App\\y' | E:/Someone/My-App/z"
    (d / "a.nbc").write_bytes(a)
    (d / "b.txt").write_bytes(b"nothing here")
    assert hide_build_folder(d, root) == 1
    out = (d / "a.nbc").read_bytes()
    assert len(out) == len(a) and b"someone" not in out.lower() and b"my-app" not in out.lower()
    assert out.startswith(rb"at E:\xxxxxxx\xx-xxx\.venv\x.py")
    assert (d / "b.txt").read_bytes() == b"nothing here"
