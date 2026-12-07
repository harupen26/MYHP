from __future__ import annotations

import copy
import csv
import json
import math
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree

import protocol
import settings


# ============================================================
# HSV -> connected component -> PCA line
# ============================================================

def load_image():
    image = cv2.imread(str(settings.IMAGE_PATH))
    if image is None:
        raise FileNotFoundError(
            f"Could not read image: {settings.IMAGE_PATH}"
        )
    return image


def hsv_orange_mask(image):
    hsv = cv2.cvtColor(
        image,
        cv2.COLOR_BGR2HSV,
    )

    h, s, v = cv2.split(hsv)

    mask = (
        (h >= settings.HSV_H_MIN)
        & (h <= settings.HSV_H_MAX)
        & (s >= settings.HSV_S_MIN)
        & (v >= settings.HSV_V_MIN)
    ).astype(np.uint8) * 255

    if settings.USE_TINY_OPENING:
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (2, 2),
        )
        mask = cv2.morphologyEx(
            mask,
            cv2.MORPH_OPEN,
            kernel,
        )

    # IMPORTANT:
    # no MORPH_CLOSE.
    # White / weak-orange gaps must stay disconnected.
    return mask


def component_to_pca_line(labels, component_id):
    ys, xs = np.where(
        labels == component_id
    )

    if len(xs) < 2:
        return None

    points = np.column_stack(
        [xs, ys]
    ).astype(np.float32)

    center = points.mean(axis=0)
    centered = points - center

    covariance = np.cov(
        centered.T
    )

    if np.shape(covariance) != (2, 2):
        return None

    eigenvalues, eigenvectors = np.linalg.eigh(
        covariance
    )

    major_index = int(
        np.argmax(eigenvalues)
    )

    major_axis = eigenvectors[
        :,
        major_index,
    ]

    projections = centered @ major_axis

    endpoint_a = (
        center
        + major_axis * projections.min()
    )

    endpoint_b = (
        center
        + major_axis * projections.max()
    )

    length = float(
        np.linalg.norm(
            endpoint_b - endpoint_a
        )
    )

    return {
        "center": center,
        "endpoint_a": endpoint_a,
        "endpoint_b": endpoint_b,
        "length_px": length,
    }


def _thin_component(mask):
    """Zhang-Suen thinning using NumPy only."""
    image = np.pad(
        (mask > 0).astype(np.uint8),
        1,
    )

    while True:
        changed = False

        for second in (False, True):
            p = image[1:-1, 1:-1]

            ring = [
                image[:-2, 1:-1],
                image[:-2, 2:],
                image[1:-1, 2:],
                image[2:, 2:],
                image[2:, 1:-1],
                image[2:, :-2],
                image[1:-1, :-2],
                image[:-2, :-2],
            ]

            neighbors = sum(ring)

            transitions = sum(
                (
                    (a == 0)
                    & (b == 1)
                ).astype(np.uint8)
                for a, b in zip(
                    ring,
                    ring[1:] + ring[:1],
                )
            )

            n, e, s, w = (
                ring[0],
                ring[2],
                ring[4],
                ring[6],
            )

            if second:
                corners = (
                    (n * e * w == 0)
                    & (n * s * w == 0)
                )
            else:
                corners = (
                    (n * e * s == 0)
                    & (e * s * w == 0)
                )

            remove = (
                (p == 1)
                & (neighbors >= 2)
                & (neighbors <= 6)
                & (transitions == 1)
                & corners
            )

            if np.any(remove):
                p[remove] = 0
                changed = True

        if not changed:
            return image[1:-1, 1:-1]


def split_y_component(mask, offset):
    """
    Split a Y-shaped connected component into two long stitch lines.

    The two long arms share the short stem's endpoint.
    Other component shapes fall back to PCA.
    """
    skeleton = _thin_component(mask)

    pixels = {
        tuple(p)
        for p in np.argwhere(skeleton)
    }

    adjacency = {}

    for y, x in pixels:
        neighbors = []

        for dy, dx in (
            (-1, 0),
            (1, 0),
            (0, -1),
            (0, 1),
            (-1, -1),
            (-1, 1),
            (1, -1),
            (1, 1),
        ):
            q = (
                y + dy,
                x + dx,
            )

            if q not in pixels:
                continue

            # Avoid triangular links at staircase pixels.
            if (
                dy
                and dx
                and (
                    (y + dy, x) in pixels
                    or (y, x + dx) in pixels
                )
            ):
                continue

            neighbors.append(q)

        adjacency[(y, x)] = set(
            neighbors
        )

    def terminal_branches():
        branches = []

        endpoints = sorted(
            p
            for p, ns in adjacency.items()
            if len(ns) == 1
        )

        for endpoint in endpoints:
            path = [endpoint]
            previous = None
            current = endpoint
            length = 0.0

            while True:
                choices = (
                    adjacency[current]
                    - {previous}
                )

                if not choices:
                    break

                nxt = min(choices)

                length += math.dist(
                    current,
                    nxt,
                )

                path.append(nxt)

                previous, current = (
                    current,
                    nxt,
                )

                if len(
                    adjacency[current]
                ) != 2:
                    break

            if len(
                adjacency[current]
            ) >= 3:
                branches.append(
                    (
                        length,
                        path,
                    )
                )

        return branches

    if not pixels:
        return []

    distance = cv2.distanceTransform(
        np.pad(
            mask.astype(np.uint8),
            1,
        ),
        cv2.DIST_L2,
        5,
    )[1:-1, 1:-1]

    width = 2.0 * float(
        np.median(
            distance[
                skeleton > 0
            ]
        )
    )

    # Ignore short side spurs relative to thread thickness.
    while True:
        short = [
            path
            for length, path
            in terminal_branches()
            if length
            < max(
                2.0,
                2.0 * width,
            )
        ]

        if not short:
            break

        for path in short:
            for p in path[:-1]:
                for q in adjacency.pop(
                    p,
                    set(),
                ):
                    if q in adjacency:
                        adjacency[q].discard(p)

    endpoints = [
        p
        for p, ns in adjacency.items()
        if len(ns) == 1
    ]

    branches = sorted(
        terminal_branches(),
        key=lambda branch: branch[0],
    )

    junctions = {
        p
        for p, ns in adjacency.items()
        if len(ns) >= 3
    }

    if (
        len(endpoints) != 3
        or len(branches) != 3
        or not junctions
    ):
        return []

    # Require one connected junction region.
    seen = set()
    pending = [min(junctions)]

    while pending:
        p = pending.pop()

        if p in seen:
            continue

        seen.add(p)

        pending.extend(
            (
                adjacency[p]
                & junctions
            )
            - seen
        )

    if seen != junctions:
        return []

    def tip(path):
        point = np.array(
            path[0][::-1],
            dtype=float,
        )

        inner = np.array(
            path[
                min(
                    len(path) - 1,
                    max(
                        1,
                        int(width),
                    ),
                )
            ][::-1],
            dtype=float,
        )

        direction = point - inner

        direction /= max(
            float(
                np.linalg.norm(
                    direction
                )
            ),
            1e-9,
        )

        # Restore the tip lost by thinning a thick line.
        for step in np.arange(
            0.5,
            width + 1.0,
            0.5,
        ):
            probe = (
                np.array(
                    path[0][::-1],
                    dtype=float,
                )
                + direction * step
            )

            x, y = np.round(
                probe
            ).astype(int)

            if not (
                0 <= y < mask.shape[0]
                and 0 <= x < mask.shape[1]
                and mask[y, x]
            ):
                break

            point = probe

        return (
            point
            + np.asarray(offset)
        )

    common = tip(
        branches[0][1]
    )

    lines = []

    for _, path in branches[1:]:
        endpoint = tip(path)

        lines.append({
            "endpoint_a": endpoint,
            "endpoint_b": common.copy(),
            "length_px": float(
                np.linalg.norm(
                    endpoint - common
                )
            ),
        })

    return lines


def extract_stitches(mask):
    count, labels, stats, _ = (
        cv2.connectedComponentsWithStats(
            mask,
            connectivity=8,
        )
    )

    stitches = []

    for component_id in range(
        1,
        count,
    ):
        area = int(
            stats[
                component_id,
                cv2.CC_STAT_AREA,
            ]
        )

        if (
            area
            < settings.MIN_COMPONENT_AREA_PX
        ):
            continue

        x, y, w, h = stats[
            component_id,
            :4,
        ]

        local_mask = (
            labels[
                y:y + h,
                x:x + w,
            ]
            == component_id
        ).astype(np.uint8)

        lines = split_y_component(
            local_mask,
            (x, y),
        )

        if not lines:
            line = component_to_pca_line(
                labels,
                component_id,
            )

            lines = (
                [line]
                if line is not None
                else []
            )

        for line in lines:
            if (
                line["length_px"]
                < settings.MIN_STITCH_LENGTH_PX
            ):
                continue

            stitches.append({
                "id": len(stitches),
                "component_id": component_id,
                "area_px": area,
                "endpoint_a": line["endpoint_a"],
                "endpoint_b": line["endpoint_b"],
                "length_px": line["length_px"],
                "symbol": None,
            })

    if not stitches:
        raise RuntimeError(
            "No orange stitch components were detected."
        )

    return stitches


# ============================================================
# k-means2 + marker
# ============================================================

def kmeans2(values):
    values = np.asarray(
        values,
        dtype=float,
    )

    centers = np.percentile(
        values,
        (30, 70),
    ).astype(float)

    for _ in range(100):
        labels = np.argmin(
            np.abs(
                values[:, None]
                - centers[None, :]
            ),
            axis=1,
        )

        new_centers = centers.copy()

        for cluster in range(2):
            selected = values[
                labels == cluster
            ]

            if len(selected):
                new_centers[
                    cluster
                ] = float(
                    selected.mean()
                )

        if np.allclose(
            new_centers,
            centers,
        ):
            centers = new_centers
            break

        centers = new_centers

    return np.sort(centers)


def classify_stitches(stitches):
    lengths = np.asarray(
        [
            stitch["length_px"]
            for stitch in stitches
        ],
        dtype=float,
    )

    cutoff = float(
        np.quantile(
            lengths,
            settings.DATA_FIT_QUANTILE,
        )
    )

    fit = lengths[
        lengths <= cutoff
    ]

    zero_center, one_center = (
        kmeans2(fit)
    )

    marker_threshold = (
        one_center
        * settings.MARKER_MIN_ONE_RATIO
    )

    for stitch in stitches:
        length = stitch[
            "length_px"
        ]

        if (
            length
            >= marker_threshold
        ):
            symbol = "M"
        else:
            symbol = (
                "0"
                if abs(
                    length - zero_center
                )
                <= abs(
                    length - one_center
                )
                else "1"
            )

        stitch["symbol"] = symbol

    zero_lengths = [
        stitch["length_px"]
        for stitch in stitches
        if stitch["symbol"] == "0"
    ]

    if not zero_lengths:
        raise RuntimeError(
            "No 0-length stitch cluster was produced."
        )

    zero_mean = float(
        np.mean(zero_lengths)
    )

    search_radius = (
        zero_mean
        * settings.NEXT_ENDPOINT_RADIUS_ZERO_RATIO
    )

    return {
        "zero_center_px": float(
            zero_center
        ),
        "one_center_px": float(
            one_center
        ),
        "marker_threshold_px": float(
            marker_threshold
        ),
        "zero_mean_px": zero_mean,
        "search_radius_px": float(
            search_radius
        ),
    }



def _nearest_length_scale_score(
    scale_px_per_mm,
    fit_lengths_px,
):
    """
    Fit only against the known fixed 0/1 physical lengths.

    This keeps nearest-length classification independent from k-means.
    """
    physical = np.asarray(
        [
            settings.ZERO_DESIGN_LENGTH_MM,
            settings.ONE_DESIGN_LENGTH_MM,
        ],
        dtype=float,
    )

    observed_mm = (
        fit_lengths_px
        / scale_px_per_mm
    )

    distances = np.abs(
        observed_mm[:, None]
        - physical[None, :]
    )

    nearest_index = np.argmin(
        distances,
        axis=1,
    )

    nearest_distance = distances[
        np.arange(
            len(observed_mm)
        ),
        nearest_index,
    ]

    normalized = (
        nearest_distance
        / physical[
            nearest_index
        ]
    )

    return float(
        np.median(normalized)
        + 0.25
        * np.quantile(
            normalized,
            0.80,
        )
    )


def estimate_nearest_length_scale(
    lengths_px,
):
    """
    Estimate px/mm without k-means.

    Candidate scales are generated by assuming each lower-distribution
    detected component could be either the configured 0 or configured 1
    length. The scale that best fits all lower-distribution lengths to
    those two known physical values is selected.
    """
    lengths_px = np.asarray(
        lengths_px,
        dtype=float,
    )

    if len(lengths_px) < 2:
        raise RuntimeError(
            "Nearest-length classification needs at least 2 stitches."
        )

    cutoff = float(
        np.quantile(
            lengths_px,
            settings.NEAREST_SCALE_FIT_QUANTILE,
        )
    )

    fit_lengths = lengths_px[
        lengths_px <= cutoff
    ]

    if len(fit_lengths) < 2:
        fit_lengths = lengths_px

    data_lengths_mm = (
        settings.ZERO_DESIGN_LENGTH_MM,
        settings.ONE_DESIGN_LENGTH_MM,
    )

    candidates = []

    for length_px in fit_lengths:
        for physical_mm in data_lengths_mm:
            if physical_mm > 0:
                candidates.append(
                    float(
                        length_px
                        / physical_mm
                    )
                )

    candidates = [
        value
        for value in candidates
        if value > 0
    ]

    if not candidates:
        raise RuntimeError(
            "Could not estimate px/mm for nearest-length classification."
        )

    best_scale = min(
        candidates,
        key=lambda scale:
            _nearest_length_scale_score(
                scale,
                fit_lengths,
            ),
    )

    return float(
        best_scale
    )


def classify_stitches_nearest_length(
    stitches,
):
    """
    Classify using configured physical lengths rather than learned
    k-means cluster centers.

    1. estimate px/mm from known 0/1 lengths;
    2. convert every detected stitch to mm;
    3. assign the symbol whose configured length is numerically closest.
    """
    lengths_px = np.asarray(
        [
            stitch["length_px"]
            for stitch in stitches
        ],
        dtype=float,
    )

    scale_px_per_mm = (
        estimate_nearest_length_scale(
            lengths_px
        )
    )

    symbols = (
        "0",
        "1",
        "M",
    )

    physical_lengths = np.asarray(
        [
            settings.ZERO_DESIGN_LENGTH_MM,
            settings.ONE_DESIGN_LENGTH_MM,
            settings.MARKER_DESIGN_LENGTH_MM,
        ],
        dtype=float,
    )

    for stitch in stitches:
        observed_mm = (
            stitch["length_px"]
            / scale_px_per_mm
        )

        distances = np.abs(
            physical_lengths
            - observed_mm
        )

        symbol_index = int(
            np.argmin(
                distances
            )
        )

        stitch["symbol"] = (
            symbols[
                symbol_index
            ]
        )

        stitch[
            "estimated_length_mm"
        ] = float(
            observed_mm
        )

        stitch[
            "nearest_design_distance_mm"
        ] = float(
            distances[
                symbol_index
            ]
        )

    zero_lengths = [
        stitch["length_px"]
        for stitch in stitches
        if stitch["symbol"] == "0"
    ]

    if not zero_lengths:
        raise RuntimeError(
            "Nearest-length classification produced no 0 stitches."
        )

    zero_mean = float(
        np.mean(
            zero_lengths
        )
    )

    search_radius = (
        zero_mean
        * settings.NEXT_ENDPOINT_RADIUS_ZERO_RATIO
    )

    return {
        "method": "nearest_length",
        "scale_px_per_mm": (
            scale_px_per_mm
        ),
        "zero_center_px": float(
            settings.ZERO_DESIGN_LENGTH_MM
            * scale_px_per_mm
        ),
        "one_center_px": float(
            settings.ONE_DESIGN_LENGTH_MM
            * scale_px_per_mm
        ),
        "marker_center_px": float(
            settings.MARKER_DESIGN_LENGTH_MM
            * scale_px_per_mm
        ),
        "marker_threshold_px": None,
        "zero_mean_px": zero_mean,
        "search_radius_px": float(
            search_radius
        ),
    }


def classification_modes_to_run():
    mode = str(
        getattr(
            settings,
            "CLASSIFICATION_MODE",
            "both",
        )
    ).strip().lower()

    aliases = {
        "kmeans": "kmean",
        "nearest": "nearest_length",
        "nearest-length": "nearest_length",
    }

    mode = aliases.get(
        mode,
        mode,
    )

    if mode == "both":
        return (
            "kmean",
            "nearest_length",
        )

    if mode in (
        "kmean",
        "nearest_length",
    ):
        return (
            mode,
        )

    raise ValueError(
        "CLASSIFICATION_MODE must be "
        "'both', 'kmean', or 'nearest_length'. "
        f"Got {mode!r}."
    )


def classify_for_mode(
    raw_stitches,
    mode,
):
    stitches = copy.deepcopy(
        raw_stitches
    )

    if mode == "kmean":
        classification = (
            classify_stitches(
                stitches
            )
        )

        classification = dict(
            classification
        )

        classification[
            "method"
        ] = "kmean"

    elif mode == "nearest_length":
        classification = (
            classify_stitches_nearest_length(
                stitches
            )
        )

    else:
        raise ValueError(
            f"Unknown classification mode: {mode}"
        )

    return (
        stitches,
        classification,
    )

# ============================================================
# Endpoint KD-tree
# ============================================================

def build_endpoint_index(stitches):
    endpoint_positions = []
    endpoint_meta = []

    for stitch in stitches:
        endpoint_positions.append(
            stitch["endpoint_a"]
        )
        endpoint_meta.append({
            "stitch_id": stitch["id"],
            "endpoint_name": "A",
        })

        endpoint_positions.append(
            stitch["endpoint_b"]
        )
        endpoint_meta.append({
            "stitch_id": stitch["id"],
            "endpoint_name": "B",
        })

    endpoint_positions = np.asarray(
        endpoint_positions,
        dtype=float,
    )

    tree = cKDTree(
        endpoint_positions
    )

    return (
        tree,
        endpoint_positions,
        endpoint_meta,
    )


def endpoint_position(
    stitch,
    endpoint_name,
):
    return (
        stitch["endpoint_a"]
        if endpoint_name == "A"
        else stitch["endpoint_b"]
    )


def opposite_endpoint_name(
    endpoint_name,
):
    return (
        "B"
        if endpoint_name == "A"
        else "A"
    )


def nearest_next_stitch(
    current_stitch_id,
    current_end_name,
    *,
    stitches,
    tree,
    endpoint_positions,
    endpoint_meta,
    search_radius,
    used_stitches,
):
    current_stitch = stitches[
        current_stitch_id
    ]

    query_point = endpoint_position(
        current_stitch,
        current_end_name,
    )

    candidate_endpoint_indices = (
        tree.query_ball_point(
            query_point,
            r=search_radius,
        )
    )

    best = None

    for endpoint_index in (
        candidate_endpoint_indices
    ):
        meta = endpoint_meta[
            endpoint_index
        ]

        next_stitch_id = meta[
            "stitch_id"
        ]

        if (
            next_stitch_id
            == current_stitch_id
        ):
            continue

        if (
            settings.AVOID_USED_STITCHES
            and next_stitch_id
            in used_stitches
        ):
            continue

        point = endpoint_positions[
            endpoint_index
        ]

        distance = float(
            np.linalg.norm(
                point - query_point
            )
        )

        if (
            best is None
            or distance
            < best["distance_px"]
        ):
            best = {
                "stitch_id": next_stitch_id,
                "entry_endpoint": meta[
                    "endpoint_name"
                ],
                "distance_px": distance,
            }

    return best


# ============================================================
# START = 0 -> M -> 1
# ============================================================

def follow_n_symbols(
    start_stitch_id,
    start_entry_endpoint,
    count,
    *,
    stitches,
    tree,
    endpoint_positions,
    endpoint_meta,
    search_radius,
):
    ordered = []

    current_stitch_id = (
        start_stitch_id
    )

    entry_endpoint = (
        start_entry_endpoint
    )

    used = set()

    for _ in range(count):
        if (
            current_stitch_id
            in used
        ):
            break

        used.add(
            current_stitch_id
        )

        exit_endpoint = (
            opposite_endpoint_name(
                entry_endpoint
            )
        )

        ordered.append({
            "stitch_id": current_stitch_id,
            "entry_endpoint": entry_endpoint,
            "exit_endpoint": exit_endpoint,
        })

        if len(ordered) >= count:
            break

        next_hit = nearest_next_stitch(
            current_stitch_id,
            exit_endpoint,
            stitches=stitches,
            tree=tree,
            endpoint_positions=(
                endpoint_positions
            ),
            endpoint_meta=(
                endpoint_meta
            ),
            search_radius=(
                search_radius
            ),
            used_stitches=used,
        )

        if next_hit is None:
            break

        current_stitch_id = (
            next_hit["stitch_id"]
        )

        entry_endpoint = (
            next_hit[
                "entry_endpoint"
            ]
        )

    return ordered


def detect_start_candidates(
    stitches,
    tree,
    endpoint_positions,
    endpoint_meta,
    search_radius,
):
    """Find every local 0-M-1 chain in its 0 -> M -> 1 direction."""

    def neighbors(
        stitch_id,
        exit_name,
        symbol,
        used,
    ):
        point = endpoint_position(
            stitches[stitch_id],
            exit_name,
        )

        indices = tree.query_ball_point(
            point,
            r=search_radius,
        )

        for index in sorted(indices):
            meta = endpoint_meta[index]
            sid = meta["stitch_id"]

            if (
                sid not in used
                and stitches[sid]["symbol"]
                == symbol
            ):
                entry = meta[
                    "endpoint_name"
                ]

                yield {
                    "stitch_id": sid,
                    "entry_endpoint": entry,
                    "exit_endpoint": (
                        opposite_endpoint_name(
                            entry
                        )
                    ),
                }

    candidates = []

    for stitch in stitches:
        if stitch["symbol"] != "0":
            continue

        for entry in ("A", "B"):
            first = {
                "stitch_id": stitch["id"],
                "entry_endpoint": entry,
                "exit_endpoint": (
                    opposite_endpoint_name(
                        entry
                    )
                ),
            }

            for marker in neighbors(
                stitch["id"],
                first["exit_endpoint"],
                "M",
                {stitch["id"]},
            ):
                for one in neighbors(
                    marker["stitch_id"],
                    marker["exit_endpoint"],
                    "1",
                    {
                        stitch["id"],
                        marker["stitch_id"],
                    },
                ):
                    candidates.append({
                        "start_stitch_id": stitch["id"],
                        "entry_endpoint": entry,
                        "chain": [
                            first,
                            marker,
                            one,
                        ],
                    })

    # One START per marker and direction.
    # Prefer the closest 0 / 1 controls.
    distinct = {}

    for candidate in candidates:
        first, marker, one = (
            candidate["chain"]
        )

        key = (
            marker["stitch_id"],
            marker["entry_endpoint"],
        )

        gap = sum(
            float(
                np.linalg.norm(
                    endpoint_position(
                        stitches[
                            a["stitch_id"]
                        ],
                        a["exit_endpoint"],
                    )
                    - endpoint_position(
                        stitches[
                            b["stitch_id"]
                        ],
                        b["entry_endpoint"],
                    )
                )
            )
            for a, b in (
                (first, marker),
                (marker, one),
            )
        )

        if (
            key not in distinct
            or gap
            < distinct[key][0]
        ):
            distinct[key] = (
                gap,
                candidate,
            )

    return [
        candidate
        for _, candidate
        in distinct.values()
    ]


# ============================================================
# Full traversal from START
# ============================================================

def traverse_from_start(
    candidate,
    *,
    stitches,
    tree,
    endpoint_positions,
    endpoint_meta,
    search_radius,
):
    chain = candidate["chain"]

    ordered = list(chain)

    used = {
        item["stitch_id"]
        for item in ordered
    }

    current = ordered[-1]

    while True:
        current_stitch_id = (
            current["stitch_id"]
        )

        current_exit = (
            current["exit_endpoint"]
        )

        next_hit = nearest_next_stitch(
            current_stitch_id,
            current_exit,
            stitches=stitches,
            tree=tree,
            endpoint_positions=(
                endpoint_positions
            ),
            endpoint_meta=(
                endpoint_meta
            ),
            search_radius=(
                search_radius
            ),
            used_stitches=used,
        )

        if next_hit is None:
            break

        next_stitch_id = (
            next_hit["stitch_id"]
        )

        if next_stitch_id in used:
            break

        entry_endpoint = (
            next_hit[
                "entry_endpoint"
            ]
        )

        exit_endpoint = (
            opposite_endpoint_name(
                entry_endpoint
            )
        )

        current = {
            "stitch_id": next_stitch_id,
            "entry_endpoint": entry_endpoint,
            "exit_endpoint": exit_endpoint,
            "gap_px": next_hit[
                "distance_px"
            ],
        }

        ordered.append(current)

        used.add(
            next_stitch_id
        )

    return ordered


# ============================================================
# Protocol parsing
# ============================================================

def remove_special_skips(
    symbols,
):
    """
    Remove:
        0 M M 0
        1 M M 1

    from DATA counting.

    START 0 M 1 is left intact.
    """
    output = []
    skips = []
    index = 0

    while index < len(symbols):
        matched = False

        for pattern in (
            settings.SPECIAL_SKIP_PATTERNS
        ):
            size = len(pattern)

            if tuple(
                symbols[
                    index:
                    index + size
                ]
            ) == tuple(pattern):
                skips.append({
                    "index": index,
                    "pattern": "".join(
                        pattern
                    ),
                })

                index += size
                matched = True
                break

        if not matched:
            output.append(
                symbols[index]
            )
            index += 1

    return output, skips


def decode_ordered_symbols(
    ordered_symbols,
):
    cleaned, special_skips = (
        remove_special_skips(
            ordered_symbols
        )
    )

    raw = "".join(cleaned)

    start_indices = [
        index
        for index in range(
            len(raw) - 2
        )
        if raw[
            index:
            index + 3
        ] == "0M1"
    ]

    packets = []

    for (
        packet_index,
        start_index,
    ) in enumerate(start_indices):
        block_start = (
            start_index + 3
        )

        block = raw[
            block_start:
            block_start
            + settings.DATA_BIT_COUNT
            + 1
        ]

        complete = (
            len(block)
            == settings.DATA_BIT_COUNT
            + 1
        )

        valid = (
            protocol.parity_valid(
                block,
                settings.DATA_BIT_COUNT,
            )
            if complete
            else False
        )

        packets.append({
            "packet_index": packet_index,
            "start_index": start_index,
            "bits": block,
            "complete": complete,
            "parity_valid": valid,
            "data": (
                block[
                    :settings.DATA_BIT_COUNT
                ]
                if complete
                else None
            ),
        })

    valid_packets = [
        packet
        for packet in packets
        if (
            packet["complete"]
            and packet[
                "parity_valid"
            ]
        )
    ]

    consensus = None
    decimal = None

    if valid_packets:
        consensus_bits = []

        for bit_index in range(
            settings.DATA_BIT_COUNT
        ):
            votes = [
                packet["data"][
                    bit_index
                ]
                for packet
                in valid_packets
            ]

            zero_votes = votes.count(
                "0"
            )

            one_votes = votes.count(
                "1"
            )

            if zero_votes > one_votes:
                consensus_bits.append(
                    "0"
                )
            elif one_votes > zero_votes:
                consensus_bits.append(
                    "1"
                )
            else:
                consensus_bits.append(
                    "?"
                )

        consensus = "".join(
            consensus_bits
        )

        if "?" not in consensus:
            decimal = int(
                consensus,
                2,
            )

    return {
        "cleaned_symbols": raw,
        "special_skips": special_skips,
        "start_indices": start_indices,
        "packets": packets,
        "valid_packet_count": len(
            valid_packets
        ),
        "consensus_binary": consensus,
        "consensus_decimal": decimal,
    }


def score_attempt(attempt):
    decoded = attempt["decoded"]

    return (
        decoded[
            "valid_packet_count"
        ],
        len(
            decoded["start_indices"]
        ),
        len(
            attempt["ordered"]
        ),
    )


def combine_start_attempts(
    attempts,
    stitches,
):
    """Combine coverage and one packet read from every detected START."""
    ranked_attempts = sorted(
        attempts,
        key=score_attempt,
        reverse=True,
    )

    covered_by_id = {}
    valid_start_packets = []
    start_reads = []

    for start_number, attempt in enumerate(
        ranked_attempts,
        start=1,
    ):
        # Each physical stitch is displayed once, even when several START
        # traversals overlap it.
        for item in attempt["ordered"]:
            covered_by_id.setdefault(
                item["stitch_id"],
                item,
            )

        # Every attempt begins with its own 0-M-1 START.  Use only the packet
        # at index zero from that attempt so a later START reached by an
        # overlapping traversal is not counted twice.
        primary = next(
            (
                packet
                for packet in attempt["decoded"]["packets"]
                if packet["start_index"] == 0
            ),
            None,
        )

        start_reads.append({
            "start_number": start_number,
            "traversed_stitch_count": len(
                attempt["ordered"]
            ),
            "complete": bool(
                primary
                and primary["complete"]
            ),
            "parity_valid": bool(
                primary
                and primary["parity_valid"]
            ),
            "data": (
                primary["data"]
                if primary is not None
                else None
            ),
            "attempt_score": list(
                score_attempt(attempt)
            ),
        })

        if (
            primary is not None
            and primary["complete"]
            and primary["parity_valid"]
        ):
            valid_start_packets.append({
                "packet": dict(primary),
                "source_start_number": (
                    start_number
                ),
                "attempt_score": (
                    score_attempt(attempt)
                ),
            })

    consensus = None
    decimal = None

    consensus_packets = []

    if valid_start_packets:
        packet_groups = {}

        for record in valid_start_packets:
            packet_groups.setdefault(
                record["packet"]["data"],
                [],
            ).append(record)

        # Prefer the value repeated by the greatest number of independent
        # STARTs.  If counts tie, use the group containing the strongest
        # complete traversal according to the existing attempt score.
        consensus, winning_records = max(
            packet_groups.items(),
            key=lambda group: (
                len(group[1]),
                max(
                    record["attempt_score"]
                    for record in group[1]
                ),
            ),
        )
        decimal = int(consensus, 2)

        for record in winning_records:
            packet = dict(record["packet"])
            packet["packet_index"] = len(
                consensus_packets
            )
            packet["source_start_number"] = (
                record["source_start_number"]
            )
            consensus_packets.append(packet)

    ordered = list(
        covered_by_id.values()
    )
    ordered_symbols = [
        stitches[item["stitch_id"]]["symbol"]
        for item in ordered
    ]

    return {
        "candidate": (
            ranked_attempts[0]["candidate"]
            if ranked_attempts
            else None
        ),
        "ordered": ordered,
        "ordered_symbols": ordered_symbols,
        "decoded": {
            "cleaned_symbols": "".join(
                ordered_symbols
            ),
            "special_skips": [],
            "start_indices": [
                0
                for _ in consensus_packets
            ],
            "packets": consensus_packets,
            "valid_packet_count": len(
                consensus_packets
            ),
            "consensus_binary": consensus,
            "consensus_decimal": decimal,
        },
        "start_attempt_count": len(
            ranked_attempts
        ),
        "decoded_start_count": len(
            valid_start_packets
        ),
        "consensus_support_count": len(
            consensus_packets
        ),
        "conflicting_start_count": (
            len(valid_start_packets)
            - len(consensus_packets)
        ),
        "start_reads": start_reads,
        "single_best": (
            ranked_attempts[0]
            if ranked_attempts
            else None
        ),
    }


# ============================================================
# Visualization
# ============================================================

def draw_all_stitches(
    image,
    stitches,
    output_file,
):
    canvas = image.copy()

    colors = {
        "0": (255, 80, 20),
        "1": (50, 210, 90),
        "M": (200, 40, 190),
    }

    endpoint_color = (
        35,
        35,
        35,
    )

    for stitch in stitches:
        a = tuple(
            np.round(
                stitch["endpoint_a"]
            ).astype(int)
        )

        b = tuple(
            np.round(
                stitch["endpoint_b"]
            ).astype(int)
        )

        cv2.line(
            canvas,
            a,
            b,
            colors[
                stitch["symbol"]
            ],
            3,
            cv2.LINE_AA,
        )

        cv2.circle(
            canvas,
            a,
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

        cv2.circle(
            canvas,
            b,
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

    cv2.imwrite(
        str(output_file),
        canvas,
    )


def draw_traversal(
    image,
    stitches,
    ordered,
    ordered_symbols,
    output_file,
):
    canvas = image.copy()

    symbol_colors = {
        "0": (255, 80, 20),
        "1": (50, 210, 90),
        "M": (200, 40, 190),
    }

    start_color = (
        0,
        0,
        255,
    )

    skip_color = (
        0,
        0,
        0,
    )

    skip_indices = set()
    index = 0

    while index < len(
        ordered_symbols
    ):
        matched = False

        for pattern in (
            settings.SPECIAL_SKIP_PATTERNS
        ):
            size = len(pattern)

            if tuple(
                ordered_symbols[
                    index:
                    index + size
                ]
            ) == tuple(pattern):
                skip_indices.update(
                    range(
                        index,
                        index + size,
                    )
                )

                index += size
                matched = True
                break

        if not matched:
            index += 1

    start_blocks = []

    for index in range(
        len(ordered_symbols) - 2
    ):
        if (
            index in skip_indices
            or index + 1
            in skip_indices
            or index + 2
            in skip_indices
        ):
            continue

        if ordered_symbols[
            index:
            index + 3
        ] == [
            "0",
            "M",
            "1",
        ]:
            start_blocks.append({
                "start": index,
                "end": index + 2,
            })

    start_indices = set()

    for block in start_blocks:
        start_indices.update(
            range(
                block["start"],
                block["end"] + 1,
            )
        )

    for (
        order_index,
        item,
    ) in enumerate(ordered):
        stitch = stitches[
            item["stitch_id"]
        ]

        entry = endpoint_position(
            stitch,
            item["entry_endpoint"],
        )

        exit_point = endpoint_position(
            stitch,
            item["exit_endpoint"],
        )

        a = tuple(
            np.round(
                entry
            ).astype(int)
        )

        b = tuple(
            np.round(
                exit_point
            ).astype(int)
        )

        if (
            order_index
            in start_indices
        ):
            color = start_color
            thickness = 4
        elif (
            order_index
            in skip_indices
        ):
            color = skip_color
            thickness = 4
        else:
            color = symbol_colors[
                stitch["symbol"]
            ]
            thickness = 3

        cv2.line(
            canvas,
            a,
            b,
            color,
            thickness,
            cv2.LINE_AA,
        )

    # Number only START markers in read order.
    for (
        packet_number,
        block,
    ) in enumerate(
        start_blocks,
        start=1,
    ):
        marker_index = (
            block["start"] + 1
        )

        if marker_index >= len(
            ordered
        ):
            continue

        item = ordered[
            marker_index
        ]

        stitch = stitches[
            item["stitch_id"]
        ]

        entry = endpoint_position(
            stitch,
            item["entry_endpoint"],
        )

        exit_point = endpoint_position(
            stitch,
            item["exit_endpoint"],
        )

        midpoint = (
            entry + exit_point
        ) / 2.0

        position = (
            int(
                round(
                    midpoint[0]
                )
            ) + 8,
            int(
                round(
                    midpoint[1]
                )
            ) - 8,
        )

        cv2.putText(
            canvas,
            str(packet_number),
            position,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            3,
            cv2.LINE_AA,
        )

        cv2.putText(
            canvas,
            str(packet_number),
            position,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 0, 0),
            1,
            cv2.LINE_AA,
        )

    if output_file is not None:
        cv2.imwrite(
            str(output_file),
            canvas,
        )

    return canvas


# ============================================================
# HSV selection
# ============================================================

def set_active_hsv(candidate):
    settings.HSV_H_MIN = int(
        candidate["h_min"]
    )

    settings.HSV_H_MAX = int(
        candidate["h_max"]
    )

    settings.HSV_S_MIN = int(
        candidate["s_min"]
    )

    settings.HSV_V_MIN = int(
        candidate["v_min"]
    )


def estimate_px_per_mm(
    classification,
):
    zero_scale = (
        classification[
            "zero_center_px"
        ]
        / settings.ZERO_DESIGN_LENGTH_MM
    )

    one_scale = (
        classification[
            "one_center_px"
        ]
        / settings.ONE_DESIGN_LENGTH_MM
    )

    return float(
        np.median(
            [
                zero_scale,
                one_scale,
            ]
        )
    )


def evaluate_hsv_candidate(
    image,
    candidate,
):
    """
    Evaluate one HSV candidate using only image-processing /
    physical-connectivity quality.

    Packet validity, parity, majority and decoded value are NOT used.
    """
    set_active_hsv(
        candidate
    )

    mask = hsv_orange_mask(
        image
    )

    result = {
        "candidate": dict(
            candidate
        ),
        "mask": mask,
        "stitches": [],
        "classification": None,
        "px_per_mm": None,
        "too_long_threshold_px": None,
        "too_short_threshold_px": None,
        "too_long_count": 0,
        "too_short_count": 0,
        "too_long_rate": 1.0,
        "too_short_rate": 1.0,
        "start_candidate_count": 0,
        "longest_traversed_count": 0,
        "coverage": 0.0,
        "score": -2.0,
        "error": None,
    }

    try:
        stitches = extract_stitches(
            mask
        )

        classification = (
            classify_stitches(
                stitches
            )
        )

        px_per_mm = estimate_px_per_mm(
            classification
        )

        marker_max_px = (
            settings.MARKER_MAX_LENGTH_MM
            * px_per_mm
        )

        too_long_threshold = (
            marker_max_px
            * settings.TOO_LONG_MARKER_RATIO
        )

        too_short_threshold = (
            classification[
                "zero_center_px"
            ]
            * settings.TOO_SHORT_ZERO_RATIO
        )

        lengths = np.asarray(
            [
                stitch["length_px"]
                for stitch in stitches
            ],
            dtype=float,
        )

        too_long_count = int(
            np.sum(
                lengths
                > too_long_threshold
            )
        )

        too_short_count = int(
            np.sum(
                lengths
                < too_short_threshold
            )
        )

        too_long_rate = (
            too_long_count
            / len(stitches)
        )

        too_short_rate = (
            too_short_count
            / len(stitches)
        )

        (
            tree,
            endpoint_positions,
            endpoint_meta,
        ) = build_endpoint_index(
            stitches
        )

        start_candidates = (
            detect_start_candidates(
                stitches,
                tree,
                endpoint_positions,
                endpoint_meta,
                classification[
                    "search_radius_px"
                ],
            )
        )

        longest_count = 0

        for start_candidate in (
            start_candidates
        ):
            ordered = traverse_from_start(
                start_candidate,
                stitches=stitches,
                tree=tree,
                endpoint_positions=(
                    endpoint_positions
                ),
                endpoint_meta=(
                    endpoint_meta
                ),
                search_radius=(
                    classification[
                        "search_radius_px"
                    ]
                ),
            )

            longest_count = max(
                longest_count,
                len(ordered),
            )

        coverage = (
            longest_count
            / len(stitches)
        )

        score = (
            coverage
            - too_long_rate
            - too_short_rate
        )

        result.update({
            "stitches": stitches,
            "classification": classification,
            "px_per_mm": px_per_mm,
            "too_long_threshold_px": float(
                too_long_threshold
            ),
            "too_short_threshold_px": float(
                too_short_threshold
            ),
            "too_long_count": too_long_count,
            "too_short_count": too_short_count,
            "too_long_rate": float(
                too_long_rate
            ),
            "too_short_rate": float(
                too_short_rate
            ),
            "start_candidate_count": len(
                start_candidates
            ),
            "longest_traversed_count": (
                longest_count
            ),
            "coverage": float(
                coverage
            ),
            "score": float(score),
        })

    except Exception as exc:
        result["error"] = str(exc)

    return result


def select_hsv_candidate(image):
    """Existing AUTO mode: evaluate all presets and choose best score."""
    results = [
        evaluate_hsv_candidate(
            image,
            candidate,
        )
        for candidate in (
            settings.HSV_CANDIDATES
        )
    ]

    valid = [
        result
        for result in results
        if (
            result[
                "classification"
            ]
            is not None
        )
    ]

    if not valid:
        raise RuntimeError(
            "All HSV candidates failed."
        )

    selected = max(
        valid,
        key=lambda result: (
            result["score"],
            result["coverage"],
            -result[
                "too_long_rate"
            ],
            -result[
                "too_short_rate"
            ],
        ),
    )

    set_active_hsv(
        selected["candidate"]
    )

    return (
        selected,
        results,
    )


def _validate_hsv_candidate(
    candidate,
):
    h_min = int(
        candidate["h_min"]
    )
    h_max = int(
        candidate["h_max"]
    )
    s_min = int(
        candidate["s_min"]
    )
    v_min = int(
        candidate["v_min"]
    )

    if not (
        0 <= h_min <= 179
    ):
        raise ValueError(
            f"HSV h_min must be 0..179, got {h_min}."
        )

    if not (
        0 <= h_max <= 179
    ):
        raise ValueError(
            f"HSV h_max must be 0..179, got {h_max}."
        )

    if h_min > h_max:
        raise ValueError(
            f"HSV h_min ({h_min}) must be <= h_max ({h_max})."
        )

    if not (
        0 <= s_min <= 255
    ):
        raise ValueError(
            f"HSV s_min must be 0..255, got {s_min}."
        )

    if not (
        0 <= v_min <= 255
    ):
        raise ValueError(
            f"HSV v_min must be 0..255, got {v_min}."
        )


def _find_hsv_preset(name):
    requested = str(
        name
    ).strip().lower()

    matches = []

    for candidate in (
        settings.HSV_CANDIDATES
    ):
        full_name = str(
            candidate["name"]
        ).strip()

        short_name = (
            full_name.split(
                " ",
                1,
            )[0]
        )

        if requested in (
            full_name.lower(),
            short_name.lower(),
        ):
            matches.append(
                candidate
            )

    if len(matches) != 1:
        available = ", ".join(
            candidate["name"]
            for candidate
            in settings.HSV_CANDIDATES
        )

        raise ValueError(
            f"Unknown HSV_PRESET_NAME={name!r}. "
            f"Available presets: {available}"
        )

    return dict(matches[0])


def _manual_hsv_candidate():
    return {
        "name": "Manual HSV",
        "h_min": int(
            settings.HSV_H_MIN
        ),
        "h_max": int(
            settings.HSV_H_MAX
        ),
        "s_min": int(
            settings.HSV_S_MIN
        ),
        "v_min": int(
            settings.HSV_V_MIN
        ),
    }


def select_hsv_for_run(image):
    """
    HSV selection entry point.

    auto:
        Test L1-L8 and select best image-processing score.

    preset:
        Use exactly HSV_PRESET_NAME.
        The score is diagnostic only.

    manual:
        Use exactly HSV_H_MIN / HSV_H_MAX / HSV_S_MIN / HSV_V_MIN.
        The score is diagnostic only.
    """
    mode = str(
        getattr(
            settings,
            "HSV_SELECTION_MODE",
            "auto",
        )
    ).strip().lower()

    if mode == "auto":
        selected, results = (
            select_hsv_candidate(
                image
            )
        )

        return (
            selected,
            results,
            mode,
        )

    if mode == "preset":
        candidate = (
            _find_hsv_preset(
                settings.HSV_PRESET_NAME
            )
        )

    elif mode == "manual":
        candidate = (
            _manual_hsv_candidate()
        )

    else:
        raise ValueError(
            "HSV_SELECTION_MODE must be "
            "'auto', 'preset', or 'manual'. "
            f"Got {mode!r}."
        )

    _validate_hsv_candidate(
        candidate
    )

    # Only this one fixed candidate is evaluated.
    # Nothing can switch it to another HSV.
    selected = evaluate_hsv_candidate(
        image,
        candidate,
    )

    if (
        selected["classification"]
        is None
    ):
        raise RuntimeError(
            f"{candidate['name']} failed: "
            f"{selected['error']}"
        )

    set_active_hsv(
        candidate
    )

    return (
        selected,
        [selected],
        mode,
    )


def hsv_result_row(result):
    candidate = result[
        "candidate"
    ]

    classification = result[
        "classification"
    ]

    return {
        "name": candidate["name"],
        "h_min": candidate["h_min"],
        "h_max": candidate["h_max"],
        "s_min": candidate["s_min"],
        "v_min": candidate["v_min"],
        "detected_stitches": len(
            result["stitches"]
        ),
        "zero_center_px": (
            classification[
                "zero_center_px"
            ]
            if classification
            is not None
            else None
        ),
        "one_center_px": (
            classification[
                "one_center_px"
            ]
            if classification
            is not None
            else None
        ),
        "too_long_threshold_px": (
            result[
                "too_long_threshold_px"
            ]
        ),
        "too_long_count": result[
            "too_long_count"
        ],
        "too_long_rate": result[
            "too_long_rate"
        ],
        "too_short_threshold_px": (
            result[
                "too_short_threshold_px"
            ]
        ),
        "too_short_count": result[
            "too_short_count"
        ],
        "too_short_rate": result[
            "too_short_rate"
        ],
        "start_candidate_count": (
            result[
                "start_candidate_count"
            ]
        ),
        "longest_traversed_count": (
            result[
                "longest_traversed_count"
            ]
        ),
        "coverage": result["coverage"],
        "score": result["score"],
        "error": result["error"],
    }


def save_hsv_score_csv(
    results,
    output_file,
):
    rows = [
        hsv_result_row(result)
        for result in results
    ]

    fieldnames = list(
        rows[0].keys()
    )

    with output_file.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
        )

        writer.writeheader()

        for row in rows:
            writer.writerow(row)


def render_all_stitches(
    image,
    stitches,
):
    canvas = image.copy()

    colors = {
        "0": (255, 80, 20),
        "1": (50, 210, 90),
        "M": (200, 40, 190),
    }

    endpoint_color = (
        35,
        35,
        35,
    )

    for stitch in stitches:
        a = tuple(
            np.round(
                stitch["endpoint_a"]
            ).astype(int)
        )

        b = tuple(
            np.round(
                stitch["endpoint_b"]
            ).astype(int)
        )

        cv2.line(
            canvas,
            a,
            b,
            colors[
                stitch["symbol"]
            ],
            3,
            cv2.LINE_AA,
        )

        cv2.circle(
            canvas,
            a,
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

        cv2.circle(
            canvas,
            b,
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

    return canvas


def resize_to_fit(
    image,
    width,
    height,
):
    source_h, source_w = (
        image.shape[:2]
    )

    scale = min(
        width / source_w,
        height / source_h,
    )

    new_w = max(
        1,
        int(
            round(
                source_w * scale
            )
        ),
    )

    new_h = max(
        1,
        int(
            round(
                source_h * scale
            )
        ),
    )

    return cv2.resize(
        image,
        (new_w, new_h),
        interpolation=cv2.INTER_AREA,
    )


def draw_hsv_comparison(
    image,
    results,
    selected,
    output_file,
):
    columns = 4
    rows = 2

    panel_w = 390
    header_h = 100
    mask_h = 250
    overlay_h = 330

    panel_h = (
        header_h
        + mask_h
        + overlay_h
    )

    canvas = np.full(
        (
            panel_h * rows,
            panel_w * columns,
            3,
        ),
        255,
        dtype=np.uint8,
    )

    selected_name = (
        selected[
            "candidate"
        ]["name"]
    )

    for (
        candidate_index,
        result,
    ) in enumerate(results):
        row = (
            candidate_index
            // columns
        )

        column = (
            candidate_index
            % columns
        )

        x0 = column * panel_w
        y0 = row * panel_h

        candidate = result[
            "candidate"
        ]

        selected_here = (
            candidate["name"]
            == selected_name
        )

        short_name = (
            candidate["name"].split(
                " ",
                1,
            )[0]
        )

        line1 = (
            short_name
            + (
                " SELECTED"
                if selected_here
                else ""
            )
        )

        line2 = (
            f"H {candidate['h_min']}-{candidate['h_max']}  "
            f"S>={candidate['s_min']}  "
            f"V>={candidate['v_min']}"
        )

        line3 = (
            f"score={result['score']:.3f}  "
            f"cov={result['coverage']:.3f}"
        )

        line4 = (
            f"N={len(result['stitches'])}  "
            f"long={result['too_long_count']}  "
            f"short={result['too_short_count']}"
        )

        for (
            line_index,
            line,
        ) in enumerate(
            (
                line1,
                line2,
                line3,
                line4,
            )
        ):
            cv2.putText(
                canvas,
                line,
                (
                    x0 + 8,
                    y0 + 20
                    + line_index * 20,
                ),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (0, 0, 0),
                1,
                cv2.LINE_AA,
            )

        mask_rgb = cv2.cvtColor(
            result["mask"],
            cv2.COLOR_GRAY2BGR,
        )

        mask_panel = resize_to_fit(
            mask_rgb,
            panel_w - 16,
            mask_h - 12,
        )

        mx = (
            x0
            + (
                panel_w
                - mask_panel.shape[1]
            ) // 2
        )

        my = (
            y0
            + header_h
            + (
                mask_h
                - mask_panel.shape[0]
            ) // 2
        )

        canvas[
            my:
            my + mask_panel.shape[0],
            mx:
            mx + mask_panel.shape[1],
        ] = mask_panel

        if result["stitches"]:
            overlay = render_all_stitches(
                image,
                result["stitches"],
            )
        else:
            overlay = image.copy()

        overlay_panel = resize_to_fit(
            overlay,
            panel_w - 16,
            overlay_h - 12,
        )

        ox = (
            x0
            + (
                panel_w
                - overlay_panel.shape[1]
            ) // 2
        )

        oy = (
            y0
            + header_h
            + mask_h
            + (
                overlay_h
                - overlay_panel.shape[0]
            ) // 2
        )

        canvas[
            oy:
            oy + overlay_panel.shape[0],
            ox:
            ox + overlay_panel.shape[1],
        ] = overlay_panel

        if selected_here:
            cv2.rectangle(
                canvas,
                (
                    x0 + 3,
                    y0 + 3,
                ),
                (
                    x0 + panel_w - 4,
                    y0 + panel_h - 4,
                ),
                (0, 0, 0),
                5,
            )

    cv2.imwrite(
        str(output_file),
        canvas,
    )


def decode_selected_hsv(
    selected,
):
    stitches = selected[
        "stitches"
    ]

    classification = selected[
        "classification"
    ]

    (
        tree,
        endpoint_positions,
        endpoint_meta,
    ) = build_endpoint_index(
        stitches
    )

    start_candidates = (
        detect_start_candidates(
            stitches,
            tree,
            endpoint_positions,
            endpoint_meta,
            classification[
                "search_radius_px"
            ],
        )
    )

    if not start_candidates:
        raise RuntimeError(
            "Selected HSV produced no 0-M-1 START candidate."
        )

    attempts = []

    for candidate in (
        start_candidates
    ):
        ordered = traverse_from_start(
            candidate,
            stitches=stitches,
            tree=tree,
            endpoint_positions=(
                endpoint_positions
            ),
            endpoint_meta=(
                endpoint_meta
            ),
            search_radius=(
                classification[
                    "search_radius_px"
                ]
            ),
        )

        ordered_symbols = [
            stitches[
                item["stitch_id"]
            ]["symbol"]
            for item in ordered
        ]

        decoded = (
            decode_ordered_symbols(
                ordered_symbols
            )
        )

        attempts.append({
            "candidate": candidate,
            "ordered": ordered,
            "ordered_symbols": (
                ordered_symbols
            ),
            "decoded": decoded,
        })

    combined = combine_start_attempts(
        attempts,
        stitches,
    )

    return (
        combined,
        start_candidates,
        attempts,
    )



# ============================================================
# Comparison visualization
# ============================================================

STYLE_ZERO_COLOR = (
    255,
    80,
    20,
)

STYLE_ONE_COLOR = (
    50,
    210,
    90,
)

STYLE_MARKER_COLOR = (
    200,
    40,
    190,
)

STYLE_ZERO_THICKNESS = int(
    getattr(
        settings,
        "ZERO_LINE_THICKNESS_PX",
        3,
    )
)

STYLE_ONE_THICKNESS = int(
    getattr(
        settings,
        "ONE_LINE_THICKNESS_PX",
        7,
    )
)

STYLE_MARKER_THICKNESS = int(
    getattr(
        settings,
        "MARKER_LINE_THICKNESS_PX",
        3,
    )
)

STYLE_MARKER_DASH_PX = int(
    getattr(
        settings,
        "MARKER_DASH_LENGTH_PX",
        11,
    )
)

STYLE_MARKER_GAP_PX = int(
    getattr(
        settings,
        "MARKER_DASH_GAP_PX",
        7,
    )
)

# Decoder label appearance. These values are controlled from settings.py.
DECODE_LABEL_FONT_SCALE = float(
    getattr(
        settings,
        "DECODE_LABEL_FONT_SCALE",
        0.72,
    )
)

DECODE_LABEL_THICKNESS_PX = int(
    getattr(
        settings,
        "DECODE_LABEL_THICKNESS_PX",
        2,
    )
)

DECODE_LABEL_OFFSET_PX = float(
    getattr(
        settings,
        "DECODE_LABEL_OFFSET_PX",
        16.0,
    )
)

DECODE_LABEL_COLOR_BGR = tuple(
    int(value)
    for value in getattr(
        settings,
        "DECODE_LABEL_COLOR_BGR",
        (0, 0, 0),
    )
)


def _point_int(point):
    return tuple(
        np.round(
            point
        ).astype(
            int
        )
    )


def _draw_dashed_line(
    canvas,
    point_a,
    point_b,
    color,
    thickness,
):
    a = np.asarray(
        point_a,
        dtype=float,
    )

    b = np.asarray(
        point_b,
        dtype=float,
    )

    vector = b - a

    length = float(
        np.linalg.norm(
            vector
        )
    )

    if length <= 1e-9:
        return

    direction = (
        vector
        / length
    )

    position = 0.0

    while position < length:
        end = min(
            length,
            position
            + STYLE_MARKER_DASH_PX,
        )

        start_point = (
            a
            + direction
            * position
        )

        end_point = (
            a
            + direction
            * end
        )

        cv2.line(
            canvas,
            _point_int(
                start_point
            ),
            _point_int(
                end_point
            ),
            color,
            thickness,
            cv2.LINE_AA,
        )

        position += (
            STYLE_MARKER_DASH_PX
            + STYLE_MARKER_GAP_PX
        )


def draw_symbol_style(
    canvas,
    point_a,
    point_b,
    symbol,
):
    if symbol == "0":
        cv2.line(
            canvas,
            _point_int(
                point_a
            ),
            _point_int(
                point_b
            ),
            STYLE_ZERO_COLOR,
            STYLE_ZERO_THICKNESS,
            cv2.LINE_AA,
        )

    elif symbol == "1":
        cv2.line(
            canvas,
            _point_int(
                point_a
            ),
            _point_int(
                point_b
            ),
            STYLE_ONE_COLOR,
            STYLE_ONE_THICKNESS,
            cv2.LINE_AA,
        )

    elif symbol == "M":
        _draw_dashed_line(
            canvas,
            point_a,
            point_b,
            STYLE_MARKER_COLOR,
            STYLE_MARKER_THICKNESS,
        )


def draw_all_stitches_comparison(
    image,
    stitches,
    output_file,
):
    canvas = image.copy()

    endpoint_color = (
        35,
        35,
        35,
    )

    for stitch in stitches:
        draw_symbol_style(
            canvas,
            stitch[
                "endpoint_a"
            ],
            stitch[
                "endpoint_b"
            ],
            stitch[
                "symbol"
            ],
        )

        cv2.circle(
            canvas,
            _point_int(
                stitch[
                    "endpoint_a"
                ]
            ),
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

        cv2.circle(
            canvas,
            _point_int(
                stitch[
                    "endpoint_b"
                ]
            ),
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

    cv2.imwrite(
        str(
            output_file
        ),
        canvas,
    )


def _rect_intersection_area(
    rect_a,
    rect_b,
    padding=3,
):
    ax0, ay0, ax1, ay1 = rect_a
    bx0, by0, bx1, by1 = rect_b

    ax0 -= padding
    ay0 -= padding
    ax1 += padding
    ay1 += padding

    bx0 -= padding
    by0 -= padding
    bx1 += padding
    by1 += padding

    width = max(
        0,
        min(
            ax1,
            bx1,
        )
        - max(
            ax0,
            bx0,
        ),
    )

    height = max(
        0,
        min(
            ay1,
            by1,
        )
        - max(
            ay0,
            by0,
        ),
    )

    return width * height


def _text_origin_and_rect(
    text,
    center,
    image_shape,
    *,
    font_scale,
    thickness,
):
    """
    Convert desired text-center position into a safe cv2 baseline origin
    and its bounding rectangle.
    """
    (
        text_width,
        text_height,
    ), baseline = cv2.getTextSize(
        str(
            text
        ),
        cv2.FONT_HERSHEY_SIMPLEX,
        font_scale,
        thickness,
    )

    image_h, image_w = (
        image_shape[
            :2
        ]
    )

    center_x = float(
        center[0]
    )

    center_y = float(
        center[1]
    )

    x = int(
        round(
            center_x
            - text_width
            / 2.0
        )
    )

    # OpenCV position is the text baseline.
    y = int(
        round(
            center_y
            + text_height
            / 2.0
        )
    )

    margin = 3

    x = min(
        max(
            margin,
            x,
        ),
        max(
            margin,
            image_w
            - text_width
            - margin,
        ),
    )

    y = min(
        max(
            text_height
            + margin,
            y,
        ),
        max(
            text_height
            + margin,
            image_h
            - baseline
            - margin,
        ),
    )

    rect = (
        x - 2,
        y - text_height - 2,
        x + text_width + 2,
        y + baseline + 2,
    )

    return (
        (
            x,
            y,
        ),
        rect,
    )


def _choose_label_position(
    text,
    point_a,
    point_b,
    image_shape,
    occupied_rectangles,
    *,
    font_scale=0.52,
    thickness=1,
    base_offset_px=13.0,
):
    """
    Place a text label close to its stitch while avoiding other labels.

    Candidate positions are generated around the stitch midpoint using
    both the local normal and tangent directions.

    The first zero-overlap candidate is used. If the image is too dense
    for a perfect placement, choose the candidate with the smallest
    overlap rather than dropping the label.
    """
    a = np.asarray(
        point_a,
        dtype=float,
    )

    b = np.asarray(
        point_b,
        dtype=float,
    )

    midpoint = (
        a + b
    ) / 2.0

    tangent = (
        b - a
    )

    tangent_length = float(
        np.linalg.norm(
            tangent
        )
    )

    if tangent_length <= 1e-9:
        tangent = np.asarray(
            [
                1.0,
                0.0,
            ],
            dtype=float,
        )
    else:
        tangent = (
            tangent
            / tangent_length
        )

    normal = np.asarray(
        [
            -tangent[1],
            tangent[0],
        ],
        dtype=float,
    )

    d = float(
        base_offset_px
    )

    # Prefer positions just beside the line. If crowded, move slightly
    # along the stitch or farther away.
    offsets = [
        (d, 0.0),
        (-d, 0.0),
        (d * 1.65, 0.0),
        (-d * 1.65, 0.0),
        (d, d * 0.85),
        (d, -d * 0.85),
        (-d, d * 0.85),
        (-d, -d * 0.85),
        (d * 2.35, 0.0),
        (-d * 2.35, 0.0),
        (d * 1.65, d * 1.35),
        (d * 1.65, -d * 1.35),
        (-d * 1.65, d * 1.35),
        (-d * 1.65, -d * 1.35),
        (0.0, d * 1.45),
        (0.0, -d * 1.45),
        (0.0, 0.0),
    ]

    best = None

    for normal_offset, tangent_offset in offsets:
        center = (
            midpoint
            + normal
            * normal_offset
            + tangent
            * tangent_offset
        )

        (
            origin,
            rect,
        ) = _text_origin_and_rect(
            text,
            center,
            image_shape,
            font_scale=(
                font_scale
            ),
            thickness=(
                thickness
            ),
        )

        overlap = sum(
            _rect_intersection_area(
                rect,
                other,
            )
            for other
            in occupied_rectangles
        )

        candidate = (
            overlap,
            origin,
            rect,
        )

        if overlap == 0:
            return (
                origin,
                rect,
            )

        if (
            best is None
            or overlap
            < best[0]
        ):
            best = candidate

    return (
        best[1],
        best[2],
    )


def _draw_decode_label(
    canvas,
    text,
    origin,
):
    """Draw only the decoded 0 / 1 / M label using settings.py."""
    cv2.putText(
        canvas,
        str(text),
        origin,
        cv2.FONT_HERSHEY_SIMPLEX,
        DECODE_LABEL_FONT_SCALE,
        DECODE_LABEL_COLOR_BGR,
        DECODE_LABEL_THICKNESS_PX,
        cv2.LINE_AA,
    )


def draw_traversal_comparison(
    image,
    stitches,
    ordered,
    ordered_symbols,
    output_file,
):
    """
    Image 03.

    Base visualization is the same 0 / 1 / M line rendering as image 02.
    On top of that, add only the decoded symbol text (0 / 1 / M) beside
    each successfully traversed physical stitch.

    START labels such as S1 / S2 are intentionally not drawn.

    Label size, thickness, distance from the stitch, and color are all
    controlled from settings.py.
    """
    canvas = image.copy()

    endpoint_color = (
        35,
        35,
        35,
    )

    # Base = same stitch visualization as image 02.
    for stitch in stitches:
        draw_symbol_style(
            canvas,
            stitch["endpoint_a"],
            stitch["endpoint_b"],
            stitch["symbol"],
        )

        cv2.circle(
            canvas,
            _point_int(stitch["endpoint_a"]),
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

        cv2.circle(
            canvas,
            _point_int(stitch["endpoint_b"]),
            2,
            endpoint_color,
            -1,
            cv2.LINE_AA,
        )

    # Add only 0 / 1 / M labels for successfully traversed stitches.
    occupied_rectangles = []

    for item, symbol in zip(
        ordered,
        ordered_symbols,
    ):
        if symbol not in (
            "0",
            "1",
            "M",
        ):
            continue

        stitch = stitches[
            item["stitch_id"]
        ]

        entry = endpoint_position(
            stitch,
            item["entry_endpoint"],
        )

        exit_point = endpoint_position(
            stitch,
            item["exit_endpoint"],
        )

        (
            origin,
            rect,
        ) = _choose_label_position(
            symbol,
            entry,
            exit_point,
            canvas.shape,
            occupied_rectangles,
            font_scale=DECODE_LABEL_FONT_SCALE,
            thickness=DECODE_LABEL_THICKNESS_PX,
            base_offset_px=DECODE_LABEL_OFFSET_PX,
        )

        _draw_decode_label(
            canvas,
            symbol,
            origin,
        )

        occupied_rectangles.append(
            rect
        )

    cv2.imwrite(
        str(output_file),
        canvas,
    )


# ============================================================
# Ground-truth binary test
# ============================================================

def _validate_expected_binary():
    if not settings.ENABLE_GROUND_TRUTH_TEST:
        return None

    expected = str(
        settings.TEST_EXPECTED_BINARY
    ).strip()

    if not expected:
        raise ValueError(
            "ENABLE_GROUND_TRUTH_TEST=True but "
            "TEST_EXPECTED_BINARY is empty."
        )

    if any(
        bit not in "01"
        for bit in expected
    ):
        raise ValueError(
            "TEST_EXPECTED_BINARY must contain only 0 and 1."
        )

    if len(
        expected
    ) != settings.DATA_BIT_COUNT:
        raise ValueError(
            "TEST_EXPECTED_BINARY length must equal "
            f"DATA_BIT_COUNT={settings.DATA_BIT_COUNT}. "
            f"Got {len(expected)}."
        )

    return expected


def _physical_protocol_structure(
    ordered_symbols,
):
    skip_indices = set()
    skip_blocks = []

    index = 0

    while index < len(
        ordered_symbols
    ):
        matched = False

        for pattern in (
            settings.SPECIAL_SKIP_PATTERNS
        ):
            size = len(
                pattern
            )

            if tuple(
                ordered_symbols[
                    index:
                    index + size
                ]
            ) == tuple(
                pattern
            ):
                indices = set(
                    range(
                        index,
                        index + size,
                    )
                )

                skip_indices.update(
                    indices
                )

                skip_blocks.append({
                    "index": index,
                    "pattern": "".join(
                        pattern
                    ),
                })

                index += size
                matched = True
                break

        if not matched:
            index += 1

    start_blocks = []

    for index in range(
        len(
            ordered_symbols
        )
        - 2
    ):
        indices = {
            index,
            index + 1,
            index + 2,
        }

        if (
            indices
            & skip_indices
        ):
            continue

        if ordered_symbols[
            index:
            index + 3
        ] == [
            "0",
            "M",
            "1",
        ]:
            start_blocks.append({
                "index": index,
                "pattern": "0M1",
            })

    valid_marker_indices = set()

    for block in start_blocks:
        valid_marker_indices.add(
            block[
                "index"
            ]
            + 1
        )

    for block in skip_blocks:
        start = block[
            "index"
        ]

        valid_marker_indices.update({
            start + 1,
            start + 2,
        })

    total_m_indices = {
        index
        for index, symbol
        in enumerate(
            ordered_symbols
        )
        if symbol == "M"
    }

    return {
        "start_blocks": start_blocks,
        "skip_blocks": skip_blocks,
        "total_m_count": len(
            total_m_indices
        ),
        "protocol_valid_m_count": len(
            total_m_indices
            & valid_marker_indices
        ),
    }


def evaluate_ground_truth(
    expected_binary,
    *,
    stitches,
    best,
):
    decoded = best[
        "decoded"
    ]

    compared_positions = 0
    binary_symbols_detected = 0
    total_correct = 0

    zero_expected = 0
    zero_correct = 0

    one_expected = 0
    one_correct = 0

    packet_results = []

    for packet in decoded[
        "packets"
    ]:
        observed_data = (
            packet[
                "bits"
            ][
                :settings.DATA_BIT_COUNT
            ]
        )

        count = min(
            len(
                observed_data
            ),
            len(
                expected_binary
            ),
        )

        packet_correct = 0

        for bit_index in range(
            count
        ):
            expected = (
                expected_binary[
                    bit_index
                ]
            )

            observed = (
                observed_data[
                    bit_index
                ]
            )

            compared_positions += 1

            if observed in (
                "0",
                "1",
            ):
                binary_symbols_detected += 1

            if expected == "0":
                zero_expected += 1

                if observed == "0":
                    zero_correct += 1

            elif expected == "1":
                one_expected += 1

                if observed == "1":
                    one_correct += 1

            if observed == expected:
                packet_correct += 1
                total_correct += 1

        packet_results.append({
            "packet_index": (
                packet[
                    "packet_index"
                ]
            ),
            "observed_data": (
                observed_data
            ),
            "compared_bits": (
                count
            ),
            "correct_bits": (
                packet_correct
            ),
            "accuracy": (
                packet_correct
                / count
                if count
                else None
            ),
        })

    physical = (
        _physical_protocol_structure(
            best[
                "ordered_symbols"
            ]
        )
    )

    return {
        "expected_binary": (
            expected_binary
        ),
        "detected_physical_stitches": len(
            stitches
        ),
        "traversed_physical_stitches": len(
            best[
                "ordered"
            ]
        ),
        "data_positions_compared": (
            compared_positions
        ),
        "binary_symbols_detected": (
            binary_symbols_detected
        ),
        "correct_bits": (
            total_correct
        ),
        "bit_accuracy": (
            total_correct
            / compared_positions
            if compared_positions
            else None
        ),
        "zero_correct": (
            zero_correct
        ),
        "zero_expected": (
            zero_expected
        ),
        "one_correct": (
            one_correct
        ),
        "one_expected": (
            one_expected
        ),
        "detected_m_count": (
            physical[
                "total_m_count"
            ]
        ),
        "protocol_valid_m_count": (
            physical[
                "protocol_valid_m_count"
            ]
        ),
        "recognized_start_count": len(
            physical[
                "start_blocks"
            ]
        ),
        "recognized_skip_count": len(
            physical[
                "skip_blocks"
            ]
        ),
        "recognized_skips": (
            physical[
                "skip_blocks"
            ]
        ),
        "packets": (
            packet_results
        ),
    }


def save_mode_stitches_csv(
    stitches,
    output_file,
):
    with Path(
        output_file
    ).open(
        "w",
        newline="",
        encoding="utf-8",
    ) as f:
        writer = csv.writer(
            f
        )

        writer.writerow([
            "stitch_id",
            "length_px",
            "estimated_length_mm",
            "symbol",
            "ax",
            "ay",
            "bx",
            "by",
        ])

        for stitch in stitches:
            writer.writerow([
                stitch[
                    "id"
                ],
                f"{stitch['length_px']:.3f}",
                (
                    f"{stitch['estimated_length_mm']:.4f}"
                    if "estimated_length_mm"
                    in stitch
                    else ""
                ),
                stitch[
                    "symbol"
                ],
                f"{stitch['endpoint_a'][0]:.3f}",
                f"{stitch['endpoint_a'][1]:.3f}",
                f"{stitch['endpoint_b'][0]:.3f}",
                f"{stitch['endpoint_b'][1]:.3f}",
            ])


def draw_decode_failure_comparison(
    image,
    stitches,
    output_file,
    message,
):
    """
    Always produce image 03 even when traversal cannot start.

    The classified stitches are still drawn with the same symbol styles,
    and the failure reason is written at the top.
    """
    canvas = image.copy()

    for stitch in stitches:
        draw_symbol_style(
            canvas,
            stitch[
                "endpoint_a"
            ],
            stitch[
                "endpoint_b"
            ],
            stitch[
                "symbol"
            ],
        )

    text = (
        "DECODE FAILED: "
        + str(
            message
        )
    )

    # White halo.
    cv2.putText(
        canvas,
        text,
        (
            15,
            30,
        ),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        (
            255,
            255,
            255,
        ),
        4,
        cv2.LINE_AA,
    )

    cv2.putText(
        canvas,
        text,
        (
            15,
            30,
        ),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        (
            0,
            0,
            255,
        ),
        2,
        cv2.LINE_AA,
    )

    cv2.imwrite(
        str(
            output_file
        ),
        canvas,
    )


def run_classification_method(
    mode,
    *,
    image,
    mask,
    raw_stitches,
    output_dir,
    expected_binary,
):
    (
        stitches,
        classification,
    ) = classify_for_mode(
        raw_stitches,
        mode,
    )

    # Image 02 is always available once classification succeeds.
    draw_all_stitches_comparison(
        image,
        stitches,
        output_dir
        / (
            f"02_{mode}_all_stitches_0_1_M.png"
        ),
    )

    decode_input = {
        "stitches": stitches,
        "classification": (
            classification
        ),
    }

    best = None
    start_candidates = []
    attempts = []
    decode_error = None

    try:
        (
            best,
            start_candidates,
            attempts,
        ) = decode_selected_hsv(
            decode_input
        )

        draw_traversal_comparison(
            image,
            stitches,
            best[
                "ordered"
            ],
            best[
                "ordered_symbols"
            ],
            output_dir
            / (
                f"03_{mode}_traversal_decode.png"
            ),
        )

    except Exception as exc:
        decode_error = str(
            exc
        )

        # Still generate image 03 so BOTH mode always produces
        # 02/03 for each classification method.
        draw_decode_failure_comparison(
            image,
            stitches,
            output_dir
            / (
                f"03_{mode}_traversal_decode.png"
            ),
            decode_error,
        )

    if settings.SAVE_CSV:
        save_mode_stitches_csv(
            stitches,
            output_dir
            / f"stitches_{mode}.csv",
        )

    test_result = None

    if (
        expected_binary is not None
        and best is not None
    ):
        ground_truth_best = (
            best.get("single_best")
            or best
        )
        test_result = (
            evaluate_ground_truth(
                expected_binary,
                stitches=stitches,
                best=ground_truth_best,
            )
        )

    return {
        "mode": mode,
        "stitches": stitches,
        "classification": (
            classification
        ),
        "best": best,
        "start_candidates": (
            start_candidates
        ),
        "attempts": attempts,
        "decode_error": (
            decode_error
        ),
        "test": test_result,
    }


def print_method_result(
    result,
):
    mode = result[
        "mode"
    ]

    best = result[
        "best"
    ]

    classification = result[
        "classification"
    ]

    print()
    print(
        "-" * 72
    )
    print(
        f"CLASSIFICATION: {mode}"
    )
    print(
        "-" * 72
    )

    print(
        "Detected stitches    :",
        len(
            result[
                "stitches"
            ]
        ),
    )

    if mode == "kmean":
        print(
            "0 center [px]       :",
            f"{classification['zero_center_px']:.2f}",
        )

        print(
            "1 center [px]       :",
            f"{classification['one_center_px']:.2f}",
        )

        print(
            "M threshold [px]    :",
            f"{classification['marker_threshold_px']:.2f}",
        )

    else:
        print(
            "Estimated px/mm     :",
            f"{classification['scale_px_per_mm']:.3f}",
        )

        print(
            "Expected 0 [px]     :",
            f"{classification['zero_center_px']:.2f}",
        )

        print(
            "Expected 1 [px]     :",
            f"{classification['one_center_px']:.2f}",
        )

        print(
            "Expected M [px]     :",
            f"{classification['marker_center_px']:.2f}",
        )

    if best is None:
        print(
            "Ordered stitches    :",
            0,
        )

        print(
            "Decode status       : FAILED"
        )

        print(
            "Reason              :",
            result[
                "decode_error"
            ],
        )

        print(
            "Valid packets        :",
            0,
        )

        print(
            "Decoded binary       :",
            None,
        )

        return

    print(
        "Ordered stitches     :",
        len(
            best[
                "ordered"
            ]
        ),
    )

    print(
        "Valid packets        :",
        best[
            "decoded"
        ][
            "valid_packet_count"
        ],
    )

    print(
        "Decoded binary       :",
        best[
            "decoded"
        ][
            "consensus_binary"
        ],
    )

    print(
        "Decoded decimal      :",
        best[
            "decoded"
        ][
            "consensus_decimal"
        ],
    )

    test = result[
        "test"
    ]

    if test is not None:
        print()
        print(
            "GROUND-TRUTH TEST"
        )

        print(
            "Expected binary     :",
            test[
                "expected_binary"
            ],
        )

        print(
            "Physical stitches   :",
            test[
                "detected_physical_stitches"
            ],
            "detected /",
            test[
                "traversed_physical_stitches"
            ],
            "traversed",
        )

        print(
            "DATA bits detected  :",
            test[
                "binary_symbols_detected"
            ],
            "/",
            test[
                "data_positions_compared"
            ],
            "compared positions",
        )

        print(
            "Correct DATA bits   :",
            test[
                "correct_bits"
            ],
            "/",
            test[
                "data_positions_compared"
            ],
            (
                f"({test['bit_accuracy'] * 100:.1f}%)"
                if test[
                    "bit_accuracy"
                ]
                is not None
                else ""
            ),
        )

        print(
            "0 correct           :",
            test[
                "zero_correct"
            ],
            "/",
            test[
                "zero_expected"
            ],
        )

        print(
            "1 correct           :",
            test[
                "one_correct"
            ],
            "/",
            test[
                "one_expected"
            ],
        )

        print(
            "M protocol-valid    :",
            test[
                "protocol_valid_m_count"
            ],
            "/",
            test[
                "detected_m_count"
            ],
            "detected M",
        )

        print(
            "Recognized skips    :",
            test[
                "recognized_skip_count"
            ],
        )


def main():
    output_dir = Path(
        settings.OUTPUT_DIR
    )

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    image = load_image()

    # --------------------------------------------------------
    # PHASE A — one common HSV mask
    # --------------------------------------------------------
    (
        selected,
        hsv_results,
        hsv_selection_mode,
    ) = select_hsv_for_run(
        image
    )

    selected_candidate = (
        selected[
            "candidate"
        ]
    )

    set_active_hsv(
        selected_candidate
    )

    if settings.SAVE_HSV_SCORE_CSV:
        save_hsv_score_csv(
            hsv_results,
            output_dir
            / "00_hsv_scores.csv",
        )

    comparison_file = (
        output_dir
        / "00_hsv_candidate_comparison.png"
    )

    if (
        settings.SAVE_HSV_COMPARISON_IMAGE
        and hsv_selection_mode
        == "auto"
    ):
        draw_hsv_comparison(
            image,
            hsv_results,
            selected,
            comparison_file,
        )

    elif comparison_file.exists():
        comparison_file.unlink()

    mask = selected[
        "mask"
    ]

    cv2.imwrite(
        str(
            output_dir
            / "01_hsv_mask.png"
        ),
        mask,
    )

    # Extract physical components exactly once.
    raw_stitches = extract_stitches(
        mask
    )

    expected_binary = (
        _validate_expected_binary()
    )

    modes = (
        classification_modes_to_run()
    )

    results = []

    for mode in modes:
        results.append(
            run_classification_method(
                mode,
                image=image,
                mask=mask,
                raw_stitches=(
                    raw_stitches
                ),
                output_dir=(
                    output_dir
                ),
                expected_binary=(
                    expected_binary
                ),
            )
        )

    # --------------------------------------------------------
    # Summary JSON
    # --------------------------------------------------------
    summary = {
        "input": str(
            settings.IMAGE_PATH
        ),
        "hsv_selection_mode": (
            hsv_selection_mode
        ),
        "hsv_threshold": {
            "name": selected_candidate[
                "name"
            ],
            "h_min": selected_candidate[
                "h_min"
            ],
            "h_max": selected_candidate[
                "h_max"
            ],
            "s_min": selected_candidate[
                "s_min"
            ],
            "v_min": selected_candidate[
                "v_min"
            ],
        },
        "classification_mode": (
            settings.CLASSIFICATION_MODE
        ),
        "payload_bit_count": settings.DATA_BIT_COUNT,
        "common_detected_components": len(
            raw_stitches
        ),
        "expected_binary_test": (
            expected_binary
        ),
        "methods": {},
    }

    for result in results:
        best = result[
            "best"
        ]

        method_summary = {
            "classification": (
                result[
                    "classification"
                ]
            ),
            "detected_stitches": len(
                result[
                    "stitches"
                ]
            ),
            "decode_error": (
                result[
                    "decode_error"
                ]
            ),
            "test": (
                result[
                    "test"
                ]
            ),
        }

        if best is not None:
            method_summary.update({
                "start_candidate_count": best.get(
                    "start_attempt_count",
                    1,
                ),
                "decoded_start_count": best.get(
                    "decoded_start_count",
                    best["decoded"][
                        "valid_packet_count"
                    ],
                ),
                "consensus_support_count": best.get(
                    "consensus_support_count",
                    best["decoded"][
                        "valid_packet_count"
                    ],
                ),
                "conflicting_start_count": best.get(
                    "conflicting_start_count",
                    0,
                ),
                "start_reads": best.get(
                    "start_reads",
                    [],
                ),
                "ordered_stitch_count": len(
                    best[
                        "ordered"
                    ]
                ),
                "ordered_symbols": "".join(
                    best[
                        "ordered_symbols"
                    ]
                ),
                "special_skips": (
                    best[
                        "decoded"
                    ][
                        "special_skips"
                    ]
                ),
                "valid_packet_count": (
                    best[
                        "decoded"
                    ][
                        "valid_packet_count"
                    ]
                ),
                "consensus_binary": (
                    best[
                        "decoded"
                    ][
                        "consensus_binary"
                    ]
                ),
                "consensus_decimal": (
                    best[
                        "decoded"
                    ][
                        "consensus_decimal"
                    ]
                ),
            })

        else:
            method_summary.update({
                "start_candidate_count": 0,
                "decoded_start_count": 0,
                "consensus_support_count": 0,
                "conflicting_start_count": 0,
                "start_reads": [],
                "ordered_stitch_count": 0,
                "ordered_symbols": "",
                "special_skips": [],
                "valid_packet_count": 0,
                "consensus_binary": None,
                "consensus_decimal": None,
            })

        summary[
            "methods"
        ][
            result[
                "mode"
            ]
        ] = method_summary

    (
        output_dir
        / "classification_comparison.json"
    ).write_text(
        json.dumps(
            summary,
            indent=2,
        ),
        encoding="utf-8",
    )

    # --------------------------------------------------------
    # Terminal
    # --------------------------------------------------------
    print("=" * 80)
    print(
        "STITCH DECODER — CLASSIFICATION COMPARISON"
    )
    print("=" * 80)

    print(
        "HSV selection mode   :",
        hsv_selection_mode,
    )

    print(
        "Selected HSV         :",
        (
            f"{selected_candidate['name']} | "
            f"H={selected_candidate['h_min']}-"
            f"{selected_candidate['h_max']}, "
            f"S>={selected_candidate['s_min']}, "
            f"V>={selected_candidate['v_min']}"
        ),
    )

    print(
        "Common components    :",
        len(
            raw_stitches
        ),
    )

    print(
        "Classification mode  :",
        settings.CLASSIFICATION_MODE,
    )

    if expected_binary is not None:
        print(
            "Ground-truth binary :",
            expected_binary,
        )

    for result in results:
        print_method_result(
            result
        )

    if (
        expected_binary is not None
        and len(
            results
        ) == 2
    ):
        print()
        print(
            "=" * 72
        )
        print(
            "GROUND-TRUTH COMPARISON"
        )
        print(
            "=" * 72
        )

        for result in results:
            test = result[
                "test"
            ]

            if test is None:
                print(
                    f"{result['mode']:<16} | "
                    "decode failed; no DATA comparison"
                )

                continue

            accuracy = (
                test[
                    "bit_accuracy"
                ]
            )

            print(
                f"{result['mode']:<16} | "
                f"bits={test['correct_bits']}/"
                f"{test['data_positions_compared']} | "
                "accuracy="
                + (
                    f"{accuracy * 100:.1f}%"
                    if accuracy
                    is not None
                    else "N/A"
                )
                + f" | M valid="
                f"{test['protocol_valid_m_count']}/"
                f"{test['detected_m_count']}"
                + f" | skips="
                f"{test['recognized_skip_count']}"
            )

    print()
    print(
        "Common HSV mask      :",
        output_dir
        / "01_hsv_mask.png",
    )

    for result in results:
        mode = result[
            "mode"
        ]

        print(
            f"{mode} image 02      :",
            output_dir
            / (
                f"02_{mode}_all_stitches_0_1_M.png"
            ),
        )

        print(
            f"{mode} image 03      :",
            output_dir
            / (
                f"03_{mode}_traversal_decode.png"
            ),
        )

    print(
        "Comparison JSON      :",
        output_dir
        / "classification_comparison.json",
    )


if __name__ == "__main__":
    main()
