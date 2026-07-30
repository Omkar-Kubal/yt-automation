import smart_crop


def test_face_framing_samples_more_frames_and_uses_multiple_detectors():
    assert smart_crop.SAMPLE_FRAMES >= 24
    assert "haarcascade_frontalface_default.xml" in smart_crop.FACE_CASCADE_FILES
    assert "haarcascade_profileface.xml" in smart_crop.FACE_CASCADE_FILES
    assert "haarcascade_upperbody.xml" in smart_crop.FACE_CASCADE_FILES
    assert smart_crop.FACE_WEIGHT >= 0.85


def test_smart_crop_filter_uses_lanczos_scaling_for_1080p_shorts(monkeypatch):
    monkeypatch.setattr(
        smart_crop,
        "_analyze_crop_center",
        lambda *_args: (0.33, "face"),
    )

    filter_string, method = smart_crop.get_smart_crop_filter(
        "source.mp4",
        start_seconds=5,
        duration=30,
    )

    assert method == "face"
    assert "crop=ih*9/16:ih:(iw-ih*9/16)*0.33:0" in filter_string
    assert "scale=1080:1920:flags=lanczos" in filter_string


def test_saliency_crop_smoothly_moves_between_detected_centers():
    filter_string, method = smart_crop.get_saliency_crop_filter(
        0.3,
        end_center=0.7,
        duration=30,
    )

    assert method == "saliency"
    assert "(0.3+(0.7-0.3)*t/30)" in filter_string
    assert "scale=1080:1920:flags=lanczos" in filter_string
