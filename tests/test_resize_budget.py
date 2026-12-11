"""resize --long-edge (#28) and --max-size / --min-quality (#29)."""

import io
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

import ipro
from .fixtures import create_oriented_image_file, create_test_image_file

IPRO = str(Path(__file__).parent.parent / 'ipro.py')


def run_ipro(*args, cwd=None):
    return subprocess.run(
        [sys.executable, IPRO] + [str(a) for a in args],
        capture_output=True, text=True, cwd=cwd,
    )


def size_of(path):
    with Image.open(path) as img:
        return img.size


def make_noisy(directory, name='busy.jpg', size=(1600, 1200)):
    """A detailed (noisy) photo-like JPEG whose size depends on quality."""
    img = Image.effect_noise(size, 64).convert('RGB')
    path = Path(directory) / name
    img.save(path, 'JPEG', quality=95)
    return path


# --- #28 --long-edge -------------------------------------------------------

class TestLongEdge:
    def test_landscape_scales_width(self, temp_dir):
        src = create_test_image_file(4032, 3024, directory=temp_dir,
                                     filename='land.jpg')
        result = run_ipro('resize', src, '--long-edge', '2500')
        assert result.returncode == 0, result.stderr
        assert size_of(temp_dir / 'resized-2500long' / 'land.jpg') == (2500, 1875)

    def test_portrait_scales_height(self, temp_dir):
        src = create_test_image_file(3024, 4032, directory=temp_dir,
                                     filename='port.jpg')
        result = run_ipro('resize', src, '--long-edge', '2500')
        assert result.returncode == 0, result.stderr
        assert size_of(temp_dir / 'resized-2500long' / 'port.jpg') == (1875, 2500)

    def test_square(self, temp_dir):
        src = create_test_image_file(1000, 1000, directory=temp_dir,
                                     filename='sq.jpg')
        result = run_ipro('resize', src, '--long-edge', '400')
        assert result.returncode == 0, result.stderr
        assert size_of(temp_dir / 'resized-400long' / 'sq.jpg') == (400, 400)

    def test_measured_after_exif_orientation(self, temp_dir):
        """Stored 400x200 with Orientation=6 displays as 200x400 portrait."""
        src = create_oriented_image_file(temp_dir, 'IMG_1.JPG',
                                         stored_size=(400, 200), orientation=6)
        result = run_ipro('resize', src, '--long-edge', '100')
        assert result.returncode == 0, result.stderr
        assert size_of(temp_dir / 'resized-100long' / 'IMG_1.JPG') == (50, 100)

    def test_never_upscales(self, temp_dir):
        src = create_test_image_file(800, 600, directory=temp_dir,
                                     filename='small.jpg')
        result = run_ipro('resize', src, '--long-edge', '2500')
        assert result.returncode == 0, result.stderr
        assert 'Skipped 2500px' in result.stdout
        assert not (temp_dir / 'resized-2500long').exists() or not any(
            (temp_dir / 'resized-2500long').iterdir())

    def test_multiple_sizes(self, temp_dir):
        src = create_test_image_file(3024, 4032, directory=temp_dir,
                                     filename='port.jpg')
        result = run_ipro('resize', src, '--long-edge', '800,1600')
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'resized'
        assert size_of(out / 'port_800.jpg') == (600, 800)
        assert size_of(out / 'port_1600.jpg') == (1200, 1600)

    @pytest.mark.parametrize('other', [['--width', '300'], ['--height', '300']])
    def test_exclusive_with_width_height(self, temp_dir, other):
        src = create_test_image_file(800, 600, directory=temp_dir,
                                     filename='a.jpg')
        result = run_ipro('resize', src, '--long-edge', '300', *other)
        assert result.returncode == 2
        assert '--long-edge' in result.stderr

    def test_mixed_batch_in_one_folder(self, temp_dir):
        """The #28 use case: one flag for landscape and portrait alike."""
        land = create_test_image_file(4032, 3024, directory=temp_dir,
                                      filename='a.jpg')
        port = create_test_image_file(3024, 4032, directory=temp_dir,
                                      filename='b.jpg')
        out = temp_dir / 'web'
        for src in (land, port):
            result = run_ipro('resize', src, '--long-edge', '2500',
                              '--output', out)
            assert result.returncode == 0, result.stderr
        assert size_of(out / 'a.jpg') == (2500, 1875)
        assert size_of(out / 'b.jpg') == (1875, 2500)


# --- #29 --max-size ---------------------------------------------------------

class TestParseFileSize:
    @pytest.mark.parametrize('text,expected', [
        ('500KB', 500 * 1024),
        ('500kb', 500 * 1024),
        ('500K', 500 * 1024),
        ('500 KB', 500 * 1024),
        ('1.5MB', int(1.5 * 1024 * 1024)),
        ('2M', 2 * 1024 * 1024),
        ('250000', 250000),
        ('250000B', 250000),
    ])
    def test_valid(self, text, expected):
        assert ipro.parse_file_size(text) == expected

    @pytest.mark.parametrize('text', ['', 'abc', '0KB', '-5KB', '5GBX', 'KB'])
    def test_invalid(self, text):
        with pytest.raises(ValueError):
            ipro.parse_file_size(text)


class TestEncodeJpegWithinBudget:
    def test_picks_highest_quality_that_fits(self):
        img = Image.effect_noise((600, 400), 64).convert('RGB')
        sizes = {}
        for q in range(70, 91):
            buf = io.BytesIO()
            img.save(buf, 'JPEG', quality=q, optimize=True)
            sizes[q] = buf.tell()
        budget = sizes[80] + 1  # q80 fits, q81 does not
        data, quality, fits = ipro.encode_jpeg_within_budget(
            img, budget, max_quality=90, min_quality=70)
        assert fits
        assert len(data) <= budget
        # JPEG size is near-monotonic in quality, so the search lands at or
        # above the last quality known to fit
        assert 80 <= quality <= 90

    def test_uses_ceiling_when_it_already_fits(self):
        img = Image.new('RGB', (200, 200), (10, 120, 200))
        data, quality, fits = ipro.encode_jpeg_within_budget(
            img, 10 * 1024 * 1024, max_quality=90, min_quality=70)
        assert (quality, fits) == (90, True)

    def test_falls_back_to_floor_when_it_cannot_fit(self):
        img = Image.effect_noise((600, 400), 64).convert('RGB')
        data, quality, fits = ipro.encode_jpeg_within_budget(
            img, 1000, max_quality=90, min_quality=70)
        assert (quality, fits) == (70, False)
        assert len(data) > 1000


class TestMaxSizeCli:
    def test_output_fits_budget_and_reports_quality(self, temp_dir):
        src = make_noisy(temp_dir)
        unconstrained = run_ipro('resize', src, '--width', '1200',
                                 '--output', temp_dir / 'full')
        assert unconstrained.returncode == 0
        full_kb = (temp_dir / 'full' / 'busy.jpg').stat().st_size / 1024
        budget_kb = int(full_kb * 0.8)

        result = run_ipro('resize', src, '--width', '1200',
                          '--max-size', f'{budget_kb}KB',
                          '--min-quality', '10')
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'resized-1200w' / 'busy.jpg'
        assert out.stat().st_size <= budget_kb * 1024
        assert ', q' in result.stdout  # e.g. "(1200x900, q74, 488 KB)"

    def test_warns_and_keeps_floor_when_budget_unreachable(self, temp_dir):
        src = make_noisy(temp_dir)
        result = run_ipro('resize', src, '--width', '1200',
                          '--max-size', '5KB', '--min-quality', '70')
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'resized-1200w' / 'busy.jpg'
        assert out.exists()
        assert out.stat().st_size > 5 * 1024
        assert 'q70' in result.stdout
        assert 'over the 5 KB budget' in result.stderr

    def test_without_max_size_line_is_unchanged(self, temp_dir):
        src = create_test_image_file(800, 600, directory=temp_dir,
                                     filename='p.jpg')
        result = run_ipro('resize', src, '--width', '400')
        assert result.returncode == 0
        assert ', q' not in result.stdout

    @pytest.mark.parametrize('args', [
        ['--max-size', 'lots'],
        ['--max-size', '0KB'],
        ['--max-size', '500KB', '--min-quality', '0'],
        ['--max-size', '500KB', '--min-quality', '95'],  # above --quality 90
    ])
    def test_invalid_arguments(self, temp_dir, args):
        src = create_test_image_file(800, 600, directory=temp_dir,
                                     filename='p.jpg')
        result = run_ipro('resize', src, '--width', '400', *args)
        assert result.returncode == 2, result.stdout

    def test_min_quality_without_max_size_is_rejected(self, temp_dir):
        src = create_test_image_file(800, 600, directory=temp_dir,
                                     filename='p.jpg')
        result = run_ipro('resize', src, '--width', '400',
                          '--min-quality', '60')
        assert result.returncode == 2
        assert '--max-size' in result.stderr

    def test_long_edge_with_max_size(self, temp_dir):
        src = make_noisy(temp_dir, size=(1200, 1600))
        result = run_ipro('resize', src, '--long-edge', '800',
                          '--max-size', '2MB')
        assert result.returncode == 0, result.stderr
        assert size_of(temp_dir / 'resized-800long' / 'busy.jpg') == (600, 800)
        assert 'q90' in result.stdout
