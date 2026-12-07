from pathlib import Path


# ============================================================
# INPUT / OUTPUT
# ============================================================

IMAGE_PATH = Path("input/cat123.png")
OUTPUT_DIR = Path("output")


# ============================================================
# PROTOCOL
# ============================================================

DATA_BIT_COUNT = 8
PARITY_MODE = "even_zero"

START_PATTERN = ("0", "M", "1")

# Physical special units appear in the ordered stitch-length stream as:
#
#   CROSS route 0 : 0 M M 0
#   CROSS route 1 : 1 M M 1
#   CORNER        : 0 M M 0
#
# X / C is a geometric needle point, not a stitch-length symbol.
SPECIAL_SKIP_PATTERNS = (
    ("0", "M", "M", "0"),
    ("1", "M", "M", "1"),
)


# ============================================================
# HSV SELECTION MODE
# ============================================================
#
# "auto"
#   Test L1-L8 and automatically select the best image-processing score.
#
# "preset"
#   Use exactly one preset from HSV_CANDIDATES.
#   Example:
#       HSV_PRESET_NAME = "L5"
#   or:
#       HSV_PRESET_NAME = "L5 Very strict"
#
# "manual"
#   Use HSV_H_MIN / HSV_H_MAX / HSV_S_MIN / HSV_V_MIN exactly.
#   No automatic HSV switching.
#
HSV_SELECTION_MODE = "auto"

# Used only when HSV_SELECTION_MODE = "preset".
HSV_PRESET_NAME = "L3 Baseline"


# ============================================================
# HSV PRESETS
# ============================================================

HSV_CANDIDATES = (
    {
        "name": "L1 Loose",
        "h_min": 2,
        "h_max": 28,
        "s_min": 65,
        "v_min": 45,
    },
    {
        "name": "L2 Mild",
        "h_min": 3,
        "h_max": 24,
        "s_min": 85,
        "v_min": 60,
    },
    {
        "name": "L3 Baseline",
        "h_min": 4,
        "h_max": 23,
        "s_min": 100,
        "v_min": 50,
    },
    {
        "name": "L4 Strict",
        "h_min": 5,
        "h_max": 22,
        "s_min": 120,
        "v_min": 45,
    },
    {
        "name": "L5 Very strict",
        "h_min": 6,
        "h_max": 20,
        "s_min": 140,
        "v_min": 40,
    },
    {
        "name": "L6 Extra strict",
        "h_min": 7,
        "h_max": 19,
        "s_min": 160,
        "v_min": 35,
    },
    {
        "name": "L7 Ultra strict",
        "h_min": 8,
        "h_max": 18,
        "s_min": 180,
        "v_min": 30,
    },
    {
        "name": "L8 Max strict",
        "h_min": 9,
        "h_max": 17,
        "s_min": 200,
        "v_min": 25,
    },
)


# ============================================================
# MANUAL HSV VALUES
# ============================================================
#
# Used exactly when:
#
#   HSV_SELECTION_MODE = "manual"
#
# Example below is the same as L3.
#
HSV_H_MIN = 4
HSV_H_MAX = 23
HSV_S_MIN = 100
HSV_V_MIN = 50


# ============================================================
# AUTO HSV SCORE PARAMETERS
# ============================================================

# Physical stitch lengths.
# Keep these aligned with the encoder.
ZERO_DESIGN_LENGTH_MM = 1.125
ONE_DESIGN_LENGTH_MM = 2.250
MARKER_DESIGN_LENGTH_MM = 4.500

# Maximum intentionally generated marker length:
# M(min) + longest DATA symbol (= 1).
MARKER_MAX_LENGTH_MM = MARKER_DESIGN_LENGTH_MM + ONE_DESIGN_LENGTH_MM

TOO_LONG_MARKER_RATIO = 1.1
TOO_SHORT_ZERO_RATIO = 0.1


# ============================================================
# STITCH COMPONENT EXTRACTION
# ============================================================

MIN_COMPONENT_AREA_PX = 4
MIN_STITCH_LENGTH_PX = 4.0

USE_TINY_OPENING = True


# ============================================================
# LENGTH CLASSIFICATION
# ============================================================

# Classification mode:
#
# "both"
#   Run both methods from the exact same HSV mask.
#
# "kmean"
#   Existing method:
#       lower length distribution -> k-means(2)
#       short cluster = 0
#       long cluster = 1
#       sufficiently long = M
#
# "nearest_length"
#   Estimate image px/mm directly from the known physical 0/1 lengths,
#   then classify each detected stitch by whichever configured physical
#   length (0 / 1 / M) is numerically closest.
#
CLASSIFICATION_MODE = "both"

# Physical stitch lengths are defined above in AUTO HSV SCORE PARAMETERS.

# The px/mm fit for nearest-length uses the lower part of the detected
# distribution, because 0/1 are fixed lengths while M can be variable.
NEAREST_SCALE_FIT_QUANTILE = 0.90


# ============================================================
# GROUND-TRUTH TEST
# ============================================================
#
# Enable this when you know the correct DATA binary pattern.
#
# Example:
#   ENABLE_GROUND_TRUTH_TEST = True
#   TEST_EXPECTED_BINARY = "011111101010"
#
# 0/1 are compared directly against this DATA pattern for every
# detected packet.
#
# M / skip note:
# A DATA binary alone does not contain the geometry-dependent CROSS
# positions. Therefore the test reports:
#   - protocol-valid M count:
#       M stitches that belong to a detected START or skip structure
#   - recognized skip count:
#       detected 0-M-M-0 / 1-M-M-1 blocks
#
ENABLE_GROUND_TRUTH_TEST = False
TEST_EXPECTED_BINARY = ""

DATA_FIT_QUANTILE = 0.90
MARKER_MIN_ONE_RATIO = 1.45


# ============================================================
# DISTANCE-ONLY TRAVERSAL
# ============================================================

NEXT_ENDPOINT_RADIUS_ZERO_RATIO = 3.00

AVOID_USED_STITCHES = True


# ============================================================
# OUTPUT
# ============================================================

SAVE_CSV = True
SAVE_HSV_SCORE_CSV = True

# This 8-candidate comparison image is generated only in "auto" mode.
SAVE_HSV_COMPARISON_IMAGE = True


# ============================================================
# DECODE LABEL VISUALIZATION
# ============================================================
#
# These settings affect only the 0 / 1 / M text drawn on
# 03_*_traversal_decode.png. They do NOT change decoding.
#
# OpenCV font scale. Larger value = larger text.
DECODE_LABEL_FONT_SCALE = 0.72

# Text stroke thickness in pixels.
DECODE_LABEL_THICKNESS_PX = 2

# Distance between the stitch and its text label in pixels.
DECODE_LABEL_OFFSET_PX = 16.0

# OpenCV uses BGR order. (0, 0, 0) = black.
DECODE_LABEL_COLOR_BGR = (0, 0, 0)
