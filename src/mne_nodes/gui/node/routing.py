"""Qt-independent orthogonal pipe routing around rectangular obstacles."""

import heapq
import math
from itertools import pairwise

# Direction indices: right, left, down, up
_DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1))
_RIGHT = 0


def _inside(x, y, rects):
    """Return True if the point lies strictly inside any rectangle."""
    for left, top, right, bottom in rects:
        if left < x < right and top < y < bottom:
            return True
    return False


def _crossed(cells, rects):
    """Return the rectangles which a path along grid lines crosses."""
    return [
        (left, top, right, bottom)
        for left, top, right, bottom in rects
        if any(
            min(x1, x2) < right
            and max(x1, x2) > left
            and min(y1, y2) < bottom
            and max(y1, y2) > top
            for (x1, y1), (x2, y2) in pairwise(cells)
        )
    ]


def _with_margins(rects, margin):
    """Return the rectangles enlarged by *margin*, or up to halfway to others.

    So there is always room for pipes between neighboring nodes, which are
    closer to each other than two margins.
    """
    margins = [[margin] * 4 for _ in rects]
    for index, rect in enumerate(rects):
        for other_index in range(index):
            other = rects[other_index]
            # Free distances to the right, below, to the left and above
            gaps = (
                other[0] - rect[2],
                other[1] - rect[3],
                rect[0] - other[2],
                rect[1] - other[3],
            )
            gap = max(gaps)
            if not 0 <= gap < 2 * margin:
                continue
            side = gaps.index(gap)
            # Sides of a rectangle are left, top, right and bottom
            own, facing = (side + 2) % 4, side
            margins[index][own] = min(margins[index][own], gap / 2)
            margins[other_index][facing] = min(margins[other_index][facing], gap / 2)
    return [
        (left - m[0], top - m[1], right + m[2], bottom + m[3])
        for (left, top, right, bottom), m in zip(rects, margins, strict=True)
    ]


def route_orthogonal(start, end, obstacles, source_rect, target_rect, margin=20.0):
    """Find an orthogonal path between an output and an input port.

    The path leaves ``start`` to the right and enters ``end`` from the left,
    keeping ``margin`` distance from all obstacles, or less between obstacles
    close to each other. It minimizes length plus a penalty for each bend.

    Parameters
    ----------
    start, end : tuple of float
        Output and input port centers.
    obstacles : list of tuple
        Rectangles ``(left, top, right, bottom)`` to avoid, without the
        source and target node.
    source_rect, target_rect : tuple
        Rectangles of the source and target node.
    margin : float
        Clearance around obstacles.

    Returns
    -------
    list of tuple | None
        The path points including ``start`` and ``end`` or None, if no route
        could be found.
    """
    rects = _with_margins([*obstacles, source_rect, target_rect], margin)
    exit_point = (max(start[0], rects[-2][2]), start[1])
    entry_point = (min(end[0], rects[-1][0]), end[1])
    if _inside(*exit_point, rects) or _inside(*entry_point, rects):
        return None
    # Only nodes in the way count. The edges of others would attract pipes far away
    # from them, since many paths are equally short.
    others, near = rects[:-2], rects[-2:]
    while True:
        path = _shortest_path(exit_point, entry_point, near, margin)
        crossed = _crossed(path, others) if path is not None else []
        if not crossed:
            break
        near = [*crossed, *near]
        others = [rect for rect in others if rect not in crossed]
    return None if path is None else simplify([start, *path, end])


def _shortest_path(exit_point, entry_point, rects, margin):
    """Return the path between two points around rectangles, None if there is none."""
    xs = {exit_point[0], entry_point[0]}
    ys = {exit_point[1], entry_point[1]}
    for left, top, right, bottom in rects:
        xs.update((left, right))
        ys.update((top, bottom))
    # A frame around everything allows routes around the whole graph.
    xs.update((min(xs) - margin, max(xs) + margin))
    ys.update((min(ys) - margin, max(ys) + margin))
    xs, ys = sorted(xs), sorted(ys)
    x_index = {x: i for i, x in enumerate(xs)}
    y_index = {y: i for i, y in enumerate(ys)}
    source = (x_index[exit_point[0]], y_index[exit_point[1]])
    target = (x_index[entry_point[0]], y_index[entry_point[1]])
    bend_penalty = margin * 3

    # Steps to the right of and below each grid point which cross an obstacle.
    # All edges are grid lines, so obstacles cover whole ranges of steps.
    columns, rows = len(xs), len(ys)
    blocked_right = [bytearray(columns) for _ in range(rows)]
    blocked_down = [bytearray(rows) for _ in range(columns)]
    for left, top, right, bottom in rects:
        first_column, last_column = x_index[left], x_index[right]
        first_row, last_row = y_index[top], y_index[bottom]
        for row in range(first_row + 1, last_row):
            blocked_right[row][first_column:last_column] = b"\x01" * (
                last_column - first_column
            )
        for column in range(first_column + 1, last_column):
            blocked_down[column][first_row:last_row] = b"\x01" * (last_row - first_row)

    def passable(a, b):
        if a[1] == b[1]:
            return not blocked_right[a[1]][min(a[0], b[0])]
        return not blocked_down[a[0]][min(a[1], b[1])]

    def heuristic(cell):
        return abs(xs[cell[0]] - entry_point[0]) + abs(ys[cell[1]] - entry_point[1])

    start_state = (source, _RIGHT)
    costs = {start_state: 0.0}
    previous = {}
    queue = [(heuristic(source), 0.0, source, _RIGHT)]
    goal_state = None
    while queue:
        _, cost, cell, direction = heapq.heappop(queue)
        if costs.get((cell, direction), math.inf) < cost:
            continue
        if cell == target:
            goal_state = (cell, direction)
            break
        for new_direction, (dx, dy) in enumerate(_DIRECTIONS):
            # No immediate reversals
            if new_direction == direction ^ 1:
                continue
            nxt = (cell[0] + dx, cell[1] + dy)
            if not (0 <= nxt[0] < columns and 0 <= nxt[1] < rows):
                continue
            if not passable(cell, nxt):
                continue
            new_cost = cost + abs(xs[nxt[0]] - xs[cell[0]])
            new_cost += abs(ys[nxt[1]] - ys[cell[1]])
            if new_direction != direction:
                new_cost += bend_penalty
            if nxt == target and new_direction != _RIGHT:
                new_cost += bend_penalty
            state = (nxt, new_direction)
            if new_cost < costs.get(state, math.inf):
                costs[state] = new_cost
                previous[state] = (cell, direction)
                heapq.heappush(
                    queue, (new_cost + heuristic(nxt), new_cost, nxt, new_direction)
                )
    if goal_state is None:
        return None

    cells = [goal_state[0]]
    state = goal_state
    while state in previous:
        state = previous[state]
        cells.append(state[0])
    cells.reverse()
    return [(xs[i], ys[j]) for i, j in cells]


def simplify(points):
    """Remove duplicate and collinear points from an orthogonal path."""
    result = []
    for point in points:
        if (
            result
            and math.isclose(point[0], result[-1][0])
            and math.isclose(point[1], result[-1][1])
        ):
            continue
        if len(result) >= 2:
            a, b = result[-2], result[-1]
            if (math.isclose(a[0], b[0]) and math.isclose(b[0], point[0])) or (
                math.isclose(a[1], b[1]) and math.isclose(b[1], point[1])
            ):
                result[-1] = point
                continue
        result.append(point)
    return result


def _assign_lanes(segments, padding):
    """Assign lane indices to segments on one line so overlaps get own lanes.

    ``segments`` are ``(low, high, key)`` tuples. Returns the lane by key for each
    connected group of overlapping segments.
    """
    result = []
    segments = sorted(segments)
    group, group_end = [], -math.inf
    for segment in [*segments, None]:
        if segment is None or segment[0] >= group_end + padding:
            if len(group) > 1:
                # Greedy interval coloring
                lane_ends = []
                lanes = {}
                for low, high, key in group:
                    for lane, end in enumerate(lane_ends):
                        if low >= end + padding:
                            lane_ends[lane] = high
                            break
                    else:
                        lane = len(lane_ends)
                        lane_ends.append(high)
                    lanes[key] = lane
                result.append(lanes)
            if segment is None:
                break
            group, group_end = [], -math.inf
        group.append(segment)
        group_end = max(group_end, segment[1])
    return result


def _room(line, low, high, axis, obstacles):
    """Return the distance from a segment to the nearest obstacle beside it."""
    other = 1 - axis
    return min(
        (
            max(rect[axis] - line, line - rect[axis + 2])
            for rect in obstacles
            if rect[other] < high and rect[other + 2] > low
        ),
        default=math.inf,
    )


def separate_overlaps(paths, padding, max_offset=None, tol=0.5, obstacles=()):
    """Spread overlapping collinear segments of different paths into lanes.

    Vertical segments sharing an x-coordinate are moved apart horizontally
    and inner horizontal segments sharing a y-coordinate are moved apart
    vertically, so that each pipe stays distinguishable and clickable.
    The first and last segment of each path (attached to the ports) keep
    their position.

    Parameters
    ----------
    paths : list of list of tuple
        Orthogonal paths as ``(x, y)`` points.
    padding : float
        Distance between neighboring lanes.
    max_offset : float | None
        Maximum distance of a lane from the original line. If the lanes
        would exceed it, the padding is reduced for this group.
    tol : float
        Tolerance to consider coordinates equal.
    obstacles : list of tuple
        Rectangles ``(left, top, right, bottom)`` the lanes must not reach. The
        padding is also reduced for groups with little room next to them.

    Returns
    -------
    list of list of tuple
        The paths with separated segments.
    """
    paths = [[tuple(point) for point in path] for path in paths]
    if padding <= 0:
        return paths
    # axis 0: vertical segments (constant x), axis 1: horizontal (constant y)
    for axis in (0, 1):
        other = 1 - axis
        lines = []
        for path_index, path in enumerate(paths):
            for index in range(1, len(path) - 2):
                a, b = path[index], path[index + 1]
                if abs(a[axis] - b[axis]) > tol or abs(a[other] - b[other]) <= tol:
                    continue
                low, high = sorted((a[other], b[other]))
                lines.append((a[axis], low, high, (path_index, index)))
        lines.sort()
        start = 0
        while start < len(lines):
            stop = start + 1
            while stop < len(lines) and lines[stop][0] - lines[start][0] <= tol:
                stop += 1
            segments = [(low, high, key) for _, low, high, key in lines[start:stop]]
            limits = {
                key: 0.8 * _room(line, low, high, axis, obstacles)
                for line, low, high, key in lines[start:stop]
            }
            for lanes in _assign_lanes(segments, padding):
                count = max(lanes.values()) + 1
                # Without overlaps, the segments keep their position.
                if count < 2:
                    continue
                limit = min(limits[key] for key in lanes)
                if max_offset is not None:
                    limit = min(limit, max_offset)
                step = min(padding, 2 * max(limit, 0.0) / (count - 1))
                for (path_index, index), lane in lanes.items():
                    offset = (lane - (count - 1) / 2) * step
                    path = paths[path_index]
                    for point_index in (index, index + 1):
                        point = list(path[point_index])
                        point[axis] += offset
                        path[point_index] = tuple(point)
            start = stop
    return paths
