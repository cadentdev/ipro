"""resize converts embedded color profiles to sRGB (#42)."""

import io
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageCms

IPRO = str(Path(__file__).parent.parent / 'ipro.py')
DATA = Path(__file__).parent / 'data'
P3_COLOR = (200, 80, 60)


def resize(*args):
    result = subprocess.run(
        [sys.executable, IPRO, 'resize'] + [str(a) for a in args],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result


def load(path):
    with Image.open(path) as img:
        img.load()
        return img


def close(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b, strict=True))


def to_srgb(img, profile):
    return ImageCms.profileToProfile(
        img, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
        ImageCms.createProfile('sRGB'), outputMode='RGB')


def profile_name(img):
    profile = ImageCms.ImageCmsProfile(io.BytesIO(img.info['icc_profile']))
    return ImageCms.getProfileDescription(profile)


@pytest.fixture
def p3_profile():
    return load(DATA / 'landscape.png').info['icc_profile']


@pytest.fixture
def p3_jpg(temp_dir, p3_profile):
    path = temp_dir / 'p3.jpg'
    Image.new('RGB', (400, 300), P3_COLOR).save(
        path, quality=95, icc_profile=p3_profile)
    return path


def test_p3_jpeg_is_converted_and_tagged_at_every_size(p3_jpg, p3_profile, temp_dir):
    expected = to_srgb(Image.new('RGB', (1, 1), P3_COLOR), p3_profile).getpixel((0, 0))
    assert not close(expected, P3_COLOR, 8)  # the sample can tell them apart

    resize(p3_jpg, '--width', '100,200')
    for width in (100, 200):
        out = load(temp_dir / 'resized' / f'p3_{width}.jpg')
        assert close(out.getpixel((50, 50)), expected)
        assert 'sRGB' in profile_name(out)


@pytest.mark.parametrize('sample', ['landscape.jpg', 'landscape.heic'])
def test_real_iphone_photo(sample, temp_dir):
    if sample.endswith('.heic'):
        pytest.importorskip('pillow_heif').register_heif_opener()
    source = load(DATA / sample)
    expected = to_srgb(source, source.info['icc_profile'])
    resize(DATA / sample, '--width', source.width, '--quality', '100',
           '--output', temp_dir)
    out = load(temp_dir / 'landscape.jpg')
    assert 'sRGB' in profile_name(out)
    # Compare average color; single pixels vary with JPEG compression
    assert close(out.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)),
                 expected.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)), 1)


def test_untagged_source_is_unchanged(temp_dir):
    path = temp_dir / 'plain.jpg'
    Image.new('RGB', (400, 300), P3_COLOR).save(path, quality=95)
    resize(path, '--width', '100')
    out = load(temp_dir / 'resized-100w' / 'plain.jpg')
    assert close(out.getpixel((50, 50)), P3_COLOR)
    assert 'icc_profile' not in out.info


def test_damaged_profile_is_ignored(temp_dir):
    path = temp_dir / 'bad.jpg'
    Image.new('RGB', (400, 300), P3_COLOR).save(
        path, quality=95, icc_profile=b'not a profile')
    resize(path, '--width', '100')
    out = load(temp_dir / 'resized-100w' / 'bad.jpg')
    assert close(out.getpixel((50, 50)), P3_COLOR)
    assert 'icc_profile' not in out.info


def test_budget_includes_the_profile(temp_dir, p3_profile):
    path = temp_dir / 'noise.jpg'
    noise = Image.effect_noise((400, 400), 80)
    Image.merge('RGB', (noise,) * 3).save(path, quality=95, icc_profile=p3_profile)
    resize(path, '--width', '300', '--max-size', '20KB', '--min-quality', '5')
    out = temp_dir / 'resized-300w' / 'noise.jpg'
    assert 'sRGB' in profile_name(load(out))
    assert out.stat().st_size <= 20 * 1024


def test_grayscale_carries_no_profile(p3_jpg, temp_dir):
    resize(p3_jpg, '--width', '100', '--grayscale')
    out = load(temp_dir / 'resized-100w' / 'p3.jpg')
    assert out.mode == 'L'
    assert 'icc_profile' not in out.info
