from pathlib import Path
from typing import Tuple


TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
TARGET_RATIO = TARGET_WIDTH / TARGET_HEIGHT
SAMPLE_FRAMES = 24
FACE_WEIGHT = 0.9
MOTION_WEIGHT = 0.1
FACE_CASCADE_FILES = (
    "haarcascade_frontalface_default.xml",
    "haarcascade_profileface.xml",
    "haarcascade_upperbody.xml",
)


def _clamp_crop_center(value: float) -> float:
    return max(0.2, min(0.8, value))


def _center_crop_filter(output_width: int, output_height: int) -> str:
    return (
        "scale=-2:ih:flags=lanczos,"
        "crop=ih*9/16:ih:(iw-ih*9/16)*0.5:0,"
        f"scale={output_width}:{output_height}:flags=lanczos:force_original_aspect_ratio=decrease,"
        f"pad={output_width}:{output_height}:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1"
    )


def get_center_crop_filter(
    output_width: int = TARGET_WIDTH,
    output_height: int = TARGET_HEIGHT,
) -> str:
    return _center_crop_filter(output_width, output_height)


def get_saliency_crop_filter(
    crop_center: float,
    end_center: float | None = None,
    duration: float = 1,
    output_width: int = TARGET_WIDTH,
    output_height: int = TARGET_HEIGHT,
) -> Tuple[str, str]:
    safe_center = _clamp_crop_center(crop_center)
    safe_end_center = _clamp_crop_center(
        end_center if end_center is not None else safe_center
    )
    safe_duration = max(1, float(duration))
    center_expression = (
        f"({safe_center}+({safe_end_center}-{safe_center})*t/{safe_duration:g})"
    )
    filter_string = (
        "scale=-2:ih:flags=lanczos,"
        f"crop=ih*9/16:ih:(iw-ih*9/16)*{center_expression}:0,"
        f"scale={output_width}:{output_height}:flags=lanczos:force_original_aspect_ratio=decrease,"
        f"pad={output_width}:{output_height}:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1"
    )
    return filter_string, "saliency"


def _analyze_crop_center(video_path: str, start_seconds: float, duration: float) -> Tuple[float, str]:
    try:
        import cv2
        import numpy as np
    except Exception:
        return 0.5, "center"

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return 0.5, "center"

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        video_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        if not total_frames or not video_width:
            return 0.5, "center"

        start_frame = int(start_seconds * fps)
        end_frame = min(int((start_seconds + duration) * fps), total_frames)
        sample_count = SAMPLE_FRAMES
        frame_step = max(1, (end_frame - start_frame) // sample_count)
        face_cascades = [
            cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / cascade_file))
            for cascade_file in FACE_CASCADE_FILES
        ]

        face_positions = []
        motion_centers = []
        previous_frame = None

        for sample_index in range(sample_count):
            frame_index = start_frame + (sample_index * frame_step)
            if frame_index >= end_frame:
                break

            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
            ok, frame = cap.read()
            if not ok:
                continue

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            for cascade in face_cascades:
                if cascade.empty():
                    continue
                faces = cascade.detectMultiScale(
                    gray,
                    scaleFactor=1.08,
                    minNeighbors=4,
                    minSize=(30, 30),
                )

                for x, _y, width, height in faces:
                    face_center = (x + (width / 2)) / video_width
                    face_area = max(1, width * height)
                    face_positions.append((face_center, face_area))

            if previous_frame is not None:
                diff = cv2.absdiff(previous_frame, gray)
                _threshold_value, threshold = cv2.threshold(
                    diff,
                    25,
                    255,
                    cv2.THRESH_BINARY,
                )
                moments = cv2.moments(threshold)
                if moments["m00"] > 0:
                    motion_centers.append(moments["m10"] / moments["m00"] / video_width)

            previous_frame = gray

        if face_positions:
            centers = np.array([center for center, _area in face_positions])
            weights = np.array([area for _center, area in face_positions])
            face_center = float(np.average(centers, weights=weights))
            if motion_centers:
                motion_center = float(np.mean(motion_centers))
                return _clamp_crop_center((face_center * FACE_WEIGHT) + (motion_center * MOTION_WEIGHT)), "face"
            return _clamp_crop_center(face_center), "face"

        if motion_centers:
            return _clamp_crop_center(float(np.mean(motion_centers))), "motion"

        return 0.5, "center"
    except Exception:
        return 0.5, "center"
    finally:
        cap.release()


def get_smart_crop_filter(
    video_path: str,
    start_seconds: float,
    duration: float,
    output_width: int = TARGET_WIDTH,
    output_height: int = TARGET_HEIGHT,
) -> Tuple[str, str]:
    crop_center, method = _analyze_crop_center(video_path, start_seconds, duration)
    if method == "center":
        return _center_crop_filter(output_width, output_height), method

    filter_string = (
        "scale=-2:ih:flags=lanczos,"
        f"crop=ih*9/16:ih:(iw-ih*9/16)*{crop_center}:0,"
        f"scale={output_width}:{output_height}:flags=lanczos:force_original_aspect_ratio=decrease,"
        f"pad={output_width}:{output_height}:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1"
    )
    return filter_string, method
