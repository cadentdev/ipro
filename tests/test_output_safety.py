"""Output safety and naming (issues #25, #31, #30).

- #25: no command may silently overwrite its own source file.
- #31: --prefix/--suffix for resize and convert, and resize adds the size
  suffix whenever it writes into the source's own folder.
- #30: no warning just because --output is outside the input's folder.
"""

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from .fixtures import create_test_image_file

IPRO = str(Path(__file__).parent.parent / 'ipro.py')


def run_ipro(*args, cwd=None):
    return subprocess.run(
        [sys.executable, IPRO] + [str(a) for a in args],
        capture_output=True, text=True, cwd=cwd,
    )


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture
def photo(temp_dir):
    return create_test_image_file(1200, 800, directory=temp_dir,
                                  filename='orig.jpg')


# --- #25: never overwrite the source -------------------------------------

class TestResizeBesideSource:
    def test_output_dot_keeps_source(self, photo, temp_dir):
        """The exact reproduction from #25."""
        before = digest(photo)
        result = run_ipro('resize', photo.name, '--width', '400',
                          '--output', '.', cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        assert digest(photo) == before
        with Image.open(photo) as img:
            assert img.size == (1200, 800)

    def test_output_dot_adds_size_suffix(self, photo, temp_dir):
        result = run_ipro('resize', photo.name, '--width', '400',
                          '--output', '.', cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'orig_400.jpg'
        with Image.open(out) as img:
            assert img.size == (400, 266)
        assert 'orig_400.jpg' in result.stdout

    def test_absolute_source_dir_adds_size_suffix(self, photo, temp_dir):
        """Any spelling of the source folder counts, not just '.'."""
        before = digest(photo)
        result = run_ipro('resize', photo, '--height', '200',
                          '--output', temp_dir)
        assert result.returncode == 0, result.stderr
        assert digest(photo) == before
        assert (temp_dir / 'orig_200.jpg').exists()

    def test_default_dir_keeps_plain_name(self, photo, temp_dir):
        """Unchanged: a single size in its own resized-* folder keeps the name."""
        result = run_ipro('resize', photo, '--width', '400')
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'resized-400w' / 'orig.jpg').exists()

    def test_other_dir_keeps_plain_name(self, photo, temp_dir):
        result = run_ipro('resize', photo, '--width', '400',
                          '--output', temp_dir / 'web')
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'web' / 'orig.jpg').exists()


class TestConvertSourceGuard:
    def test_jpeg_to_jpeg_beside_source_refused(self, temp_dir):
        src = create_test_image_file(600, 400, directory=temp_dir,
                                     filename='pic.jpg')
        before = digest(src)
        result = run_ipro('convert', src.name, '--format', 'jpeg',
                          '--output', '.', cwd=temp_dir)
        assert result.returncode == 2
        assert 'same as the input' in result.stderr
        assert '--force' in result.stderr
        assert digest(src) == before

    def test_force_allows_overwriting_source(self, temp_dir):
        src = create_test_image_file(600, 400, directory=temp_dir,
                                     filename='pic.jpg')
        before = digest(src)
        result = run_ipro('convert', src.name, '--format', 'jpeg',
                          '--quality', '30', '--output', '.', '--force',
                          cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        assert digest(src) != before

    def test_different_extension_beside_source_is_fine(self, photo, temp_dir):
        result = run_ipro('convert', photo.name, '--format', 'png',
                          '--output', '.', cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'orig.png').exists()


class TestRotateSourceGuard:
    def test_rotate_beside_source_refused(self, photo, temp_dir):
        before = digest(photo)
        result = run_ipro('rotate', photo.name, '--degrees', '90',
                          '--output', '.', cwd=temp_dir)
        assert result.returncode == 2
        assert 'same as the input' in result.stderr
        assert digest(photo) == before

    def test_rotate_force_overwrites_source(self, photo, temp_dir):
        result = run_ipro('rotate', photo.name, '--degrees', '90',
                          '--output', '.', '--force', cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        with Image.open(photo) as img:
            assert img.size == (800, 1200)


# --- #31: --prefix / --suffix --------------------------------------------

class TestPrefixSuffix:
    def test_resize_suffix_single_size(self, photo, temp_dir):
        result = run_ipro('resize', photo, '--width', '400',
                          '--suffix', '-web')
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'resized-400w' / 'orig-web.jpg').exists()

    def test_resize_prefix_and_suffix_multi_size(self, photo, temp_dir):
        result = run_ipro('resize', photo, '--width', '300,600',
                          '--prefix', 'blog-', '--suffix', '-web')
        assert result.returncode == 0, result.stderr
        names = sorted(p.name for p in (temp_dir / 'resized').iterdir())
        assert names == ['blog-orig-web_300.jpg', 'blog-orig-web_600.jpg']

    def test_resize_suffix_beside_source_still_adds_size(self, photo,
                                                         temp_dir):
        result = run_ipro('resize', photo.name, '--width', '400',
                          '--suffix', '-web', '--output', '.', cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'orig-web_400.jpg').exists()

    def test_convert_suffix(self, photo, temp_dir):
        result = run_ipro('convert', photo, '--format', 'webp',
                          '--suffix', '-web')
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'converted' / 'orig-web.webp').exists()

    def test_convert_suffix_avoids_source_collision(self, temp_dir):
        src = create_test_image_file(600, 400, directory=temp_dir,
                                     filename='pic.jpg')
        before = digest(src)
        result = run_ipro('convert', src.name, '--format', 'jpeg',
                          '--suffix', '-small', '--output', '.', cwd=temp_dir)
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'pic-small.jpg').exists()
        assert digest(src) == before

    def test_convert_prefix(self, photo, temp_dir):
        result = run_ipro('convert', photo, '--format', 'png',
                          '--prefix', 'x-')
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'converted' / 'x-orig.png').exists()

    def test_prefix_suffix_flow_through_chain(self, photo, temp_dir):
        result = run_ipro('resize', photo, '--width', '400',
                          '--suffix', '-web', '+', 'convert', '--format',
                          'webp')
        assert result.returncode == 0, result.stderr
        assert (temp_dir / 'converted' / 'orig-web.webp').exists()

    @pytest.mark.parametrize('bad', ['a/b', 'a\\b', '..'])
    def test_rejects_path_characters(self, photo, bad):
        for cmd in (['resize', photo, '--width', '400'],
                    ['convert', photo, '--format', 'png']):
            result = run_ipro(*cmd, '--suffix', bad)
            assert result.returncode == 2, (cmd, result.stderr)
            assert 'suffix' in result.stderr.lower()


# --- #30: no "outside the directory tree" warning -------------------------

class TestNoOutsideTreeWarning:
    def test_resize_to_other_dir_is_quiet(self, photo, tmp_path_factory):
        elsewhere = tmp_path_factory.mktemp('elsewhere').resolve()
        result = run_ipro('resize', photo, '--width', '400',
                          '--output', elsewhere)
        assert result.returncode == 0, result.stderr
        assert 'outside' not in result.stderr.lower()
        assert result.stderr == ''

    def test_convert_to_other_dir_is_quiet(self, photo, tmp_path_factory):
        elsewhere = tmp_path_factory.mktemp('elsewhere').resolve()
        result = run_ipro('convert', photo, '--format', 'png',
                          '--output', elsewhere)
        assert result.returncode == 0, result.stderr
        assert 'outside' not in result.stderr.lower()


# --- A failed in-place write must not delete the source (--force) ---------

class TestFailedInPlaceWriteKeepsSource:
    @pytest.fixture
    def failing_save(self, monkeypatch):
        """Make Image.save write a partial file, then fail."""
        def boom(self, fp, *args, **kwargs):
            Path(fp).write_bytes(b'partial')
            raise OSError('disk full')
        monkeypatch.setattr(Image.Image, 'save', boom)

    def test_convert_in_place_failure_keeps_source(self, photo, failing_save):
        import ipro
        before = digest(photo)
        assert ipro.convert_image(photo, photo, 'jpeg') is False
        assert digest(photo) == before
        assert sorted(p.name for p in photo.parent.iterdir()) == ['orig.jpg']

    def test_rotate_in_place_failure_keeps_source(self, photo, failing_save):
        import ipro
        before = digest(photo)
        with pytest.raises(OSError):
            ipro.rotate_image(photo, photo, 90)
        assert digest(photo) == before
        assert sorted(p.name for p in photo.parent.iterdir()) == ['orig.jpg']

    def test_convert_success_leaves_no_temp_files(self, photo, temp_dir):
        result = run_ipro('convert', photo, '--format', 'png')
        assert result.returncode == 0, result.stderr
        assert [p.name for p in (temp_dir / 'converted').iterdir()] == [
            'orig.png']
