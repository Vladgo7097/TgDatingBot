from scripts.photo_quality_notify import image_size, is_low_res


def test_image_size_reads_jpeg(tmp_path):
    path = tmp_path / "photo.jpg"
    # SOI + SOF0(17) + precision 8 + height 45 + width 51
    path.write_bytes(
        b"\xff\xd8\xff\xc0\x00\x11\x08\x00\x2d\x00\x33" + b"\x00" * 16
    )
    assert image_size(str(path)) == (51, 45)


def test_image_size_reads_png(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        + (51).to_bytes(4, "big")
        + (45).to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00"
    )
    assert image_size(str(path)) == (51, 45)


def test_image_size_unknown_format(tmp_path):
    path = tmp_path / "photo.webp"
    path.write_bytes(b"RIFF....WEBP")
    assert image_size(str(path)) is None


def test_low_res_threshold():
    assert is_low_res(51, 90, 200)
    assert is_low_res(90, 51, 200)
    assert not is_low_res(723, 1280, 200)
    assert not is_low_res(200, 300, 200)
