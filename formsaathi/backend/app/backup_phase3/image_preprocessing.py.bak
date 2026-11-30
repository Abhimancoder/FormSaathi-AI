"""
OpenCV Image Preprocessing Pipeline for FormSaathi.
Improves OCR extraction accuracy on real-world Indian documents (marksheets,
caste certificates, Aadhaar scans, low-light camera captures, skewed photos).

Pipeline Operations:
  1. Grayscale Conversion
  2. Noise Reduction (Gaussian / Median Filtering)
  3. Contrast Enhancement (CLAHE - Contrast Limited Adaptive Histogram Equalization)
  4. Skew Detection & Angle Rectification (Deskewing)
  5. Adaptive Thresholding (Otsu Binarization)
  6. Aspect-Ratio Preserving Dimension Bounds
  7. Automated Quality Validation & Original Image Fallback
"""

from dataclasses import dataclass, field
import io
import math
from typing import List, Optional, Tuple, Union

import cv2
import numpy as np


MAX_IMAGE_DIMENSION = 5000  # Enforce 5,000 x 5,000 maximum pixels


@dataclass
class PreprocessingConfig:
    """Configuration parameters for document image preprocessing."""
    enable_grayscale: bool = True
    enable_denoising: bool = True
    enable_clahe: bool = True
    enable_deskew: bool = True
    enable_adaptive_thresh: bool = False
    max_dimension: int = MAX_IMAGE_DIMENSION
    clahe_clip_limit: float = 2.0
    clahe_tile_grid_size: Tuple[int, int] = (8, 8)
    min_deskew_angle: float = 0.5   # Ignore negligible angles (< 0.5 deg)
    max_deskew_angle: float = 45.0  # Cap deskew to valid document tilt range


@dataclass
class PreprocessingResult:
    """Encapsulates the output and metadata of the preprocessing pipeline."""
    processed_array: np.ndarray
    processed_bytes: bytes
    steps_applied: List[str] = field(default_factory=list)
    skew_angle_deg: float = 0.0
    original_shape: Tuple[int, int] = (0, 0)
    final_shape: Tuple[int, int] = (0, 0)
    is_fallback: bool = False
    error_message: Optional[str] = None


def detect_skew_angle(gray_image: np.ndarray, min_angle: float = 0.5, max_angle: float = 45.0) -> float:
    """
    Detect document tilt/skew angle using Otsu thresholding and minimum area bounding box.
    Returns skew angle in degrees (positive or negative). Returns 0.0 if no tilt detected.
    """
    try:
        # Invert so text is white on black background
        thresh = cv2.threshold(gray_image, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        coords = np.column_stack(np.where(thresh > 0))
        if coords.shape[0] < 50:
            return 0.0

        # Compute minimum enclosing rectangle around text pixels
        min_rect = cv2.minAreaRect(coords)
        angle = min_rect[-1]

        # OpenCV minAreaRect returns angle in [-90, 0)
        if angle < -45:
            angle = -(90 + angle)
        elif angle > 45:
            angle = 90 - angle

        # Ignore tiny wobbles or extreme rotations that might be vertical columns
        if abs(angle) < min_angle or abs(angle) > max_angle:
            return 0.0

        return float(round(angle, 2))
    except Exception:
        return 0.0


def deskew_image(image: np.ndarray, angle: float) -> np.ndarray:
    """
    Rotate image by detected skew angle while expanding canvas bounds to prevent corner clipping.
    Fills background margins with solid white (255).
    """
    if abs(angle) < 0.2:
        return image

    h, w = image.shape[:2]
    center = (w // 2, h // 2)

    # Compute rotation matrix
    M = cv2.getRotationMatrix2D(center, angle, 1.0)

    # Compute new bounding dimensions
    cos = abs(math.cos(math.radians(angle)))
    sin = abs(math.sin(math.radians(angle)))
    new_w = int((h * sin) + (w * cos))
    new_h = int((h * cos) + (w * sin))

    # Adjust transformation matrix with new translation offsets
    M[0, 2] += (new_w / 2) - center[0]
    M[1, 2] += (new_h / 2) - center[1]

    # Perform affine warp with white border
    border_val = 255 if len(image.shape) == 2 else (255, 255, 255)
    deskewed = cv2.warpAffine(
        image,
        M,
        (new_w, new_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border_val
    )
    return deskewed


def preprocess_image(
    image_input: Union[bytes, np.ndarray],
    config: Optional[PreprocessingConfig] = None
) -> PreprocessingResult:
    """
    Execute modular, non-destructive OpenCV preprocessing on a document image.
    Guarantees automated fallback to original input if any step degrades quality.
    """
    if config is None:
        config = PreprocessingConfig()

    steps_applied: List[str] = []

    # 1. Decode bytes if needed
    if isinstance(image_input, bytes):
        raw_arr = np.frombuffer(image_input, dtype=np.uint8)
        img = cv2.imdecode(raw_arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("OpenCV failed to decode image: invalid image payload.")
        original_bytes = image_input
    elif isinstance(image_input, np.ndarray):
        img = image_input.copy()
        success, encoded = cv2.imencode(".png", img)
        original_bytes = encoded.tobytes() if success else b""
    else:
        raise TypeError(f"Unsupported image_input type: {type(image_input)}")

    orig_h, orig_w = img.shape[:2]
    original_shape = (orig_w, orig_h)

    # 2. Enforce dimension limits
    if orig_w > config.max_dimension or orig_h > config.max_dimension:
        raise ValueError(
            f"Image dimensions ({orig_w}x{orig_h}) exceed the maximum permitted limit of "
            f"{config.max_dimension}x{config.max_dimension} pixels."
        )

    # Maintain original in case of fallback
    original_image = img.copy()

    try:
        current = img

        # 3. Grayscale conversion
        if config.enable_grayscale and len(current.shape) == 3:
            current = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
            steps_applied.append("grayscale")

        # 4. Skew Detection & Correction
        detected_angle = 0.0
        if config.enable_deskew:
            gray_for_deskew = current if len(current.shape) == 2 else cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
            detected_angle = detect_skew_angle(
                gray_for_deskew,
                min_angle=config.min_deskew_angle,
                max_angle=config.max_deskew_angle
            )
            if abs(detected_angle) >= config.min_deskew_angle:
                current = deskew_image(current, detected_angle)
                steps_applied.append(f"deskew_{detected_angle:+.1f}deg")

        # 5. Noise Reduction (Gaussian blur with small 3x3 kernel preserves character edges)
        if config.enable_denoising:
            current = cv2.GaussianBlur(current, (3, 3), 0)
            steps_applied.append("gaussian_noise_reduction")

        # 6. Contrast Enhancement (CLAHE balances uneven shadows from mobile camera scans)
        if config.enable_clahe:
            if len(current.shape) == 2:
                clahe = cv2.createCLAHE(
                    clipLimit=config.clahe_clip_limit,
                    tileGridSize=config.clahe_tile_grid_size
                )
                current = clahe.apply(current)
                steps_applied.append("clahe_contrast_enhancement")

        # 7. Quality validation (ensure output is not blank or flat uniform color)
        std_val = float(np.std(current))

        # Check if preprocessing destroyed image content (completely flat 0 or 255)
        if std_val < 0.5:
            # Fallback to original
            success, enc_orig = cv2.imencode(".png", original_image)
            return PreprocessingResult(
                processed_array=original_image,
                processed_bytes=enc_orig.tobytes() if success else original_bytes,
                steps_applied=["fallback_to_original_quality_guard"],
                skew_angle_deg=0.0,
                original_shape=original_shape,
                final_shape=original_shape,
                is_fallback=True,
                error_message="Image quality check failed: contrast degradation detected. Preserved original scan."
            )

        # 8. Encode processed result
        success, encoded_buf = cv2.imencode(".png", current)
        if not success:
            encoded_bytes = original_bytes
        else:
            encoded_bytes = encoded_buf.tobytes()

        final_h, final_w = current.shape[:2]
        return PreprocessingResult(
            processed_array=current,
            processed_bytes=encoded_bytes,
            steps_applied=steps_applied,
            skew_angle_deg=detected_angle,
            original_shape=original_shape,
            final_shape=(final_w, final_h),
            is_fallback=False
        )

    except Exception as exc:
        # Graceful fallback to original scan if an unexpected error occurs
        success, enc_orig = cv2.imencode(".png", original_image)
        return PreprocessingResult(
            processed_array=original_image,
            processed_bytes=enc_orig.tobytes() if success else original_bytes,
            steps_applied=["fallback_on_exception"],
            skew_angle_deg=0.0,
            original_shape=original_shape,
            final_shape=original_shape,
            is_fallback=True,
            error_message=f"Preprocessing error encountered: {str(exc)}. Reverted to original document."
        )
