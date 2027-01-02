"""Gravity-supported isometric puzzles and scoring for Cube Count."""

import random
import re

TEMPLATE = "cube-count"
ROUNDS = 8
TIMER_SECONDS = 25
MAX_COUNT = 125
DIGITS = re.compile(r"[0-9]{1,3}")


def make_puzzle(round_number, rng=random):
    size, height, difficulty = (
        (3, 2, "Easy") if round_number <= 2
        else (4, 3, "Medium") if round_number <= 5
        else (5, 5, "Tricky")
    )
    # The camera looks from positive x and y. A column never rises above its
    # neighbors farther from the camera, keeping every top visible.
    grid = [[0] * size for _ in range(size)]
    for y in range(size):
        for x in range(size):
            limit = min(grid[y - 1][x] if y else height, grid[y][x - 1] if x else height)
            floor = 1 if x < size - 1 and y < size - 1 else 0
            grid[y][x] = rng.randint(floor, limit)
    grid[0][0] = height

    return {
        "difficulty": difficulty,
        "exactTotal": sum(map(sum, grid)),
        "columnHeights": grid,
        "faces": project_faces(grid),
    }


def project_faces(grid):
    size = len(grid)

    def project(corners):
        return [[(x - y) * 20, (x + y) * 10 - z * 20] for x, y, z in corners]

    faces = []
    # Paint far columns first. Omit any face still touching another cube.
    for depth in range(2 * size - 1):
        for y in range(size):
            x = depth - y
            if not 0 <= x < size or not (height := grid[y][x]):
                continue
            east = grid[y][x + 1] if x + 1 < size else 0
            south = grid[y + 1][x] if y + 1 < size else 0
            for z in range(east, height):
                faces.append(["east", project(((x + 1, y, z), (x + 1, y + 1, z),
                                               (x + 1, y + 1, z + 1), (x + 1, y, z + 1)))])
            for z in range(south, height):
                faces.append(["south", project(((x, y + 1, z), (x + 1, y + 1, z),
                                                (x + 1, y + 1, z + 1), (x, y + 1, z + 1)))])
            faces.append(["top", project(((x, y, height), (x + 1, y, height),
                                          (x + 1, y + 1, height), (x, y + 1, height)))])
    return faces


def parse_guess(raw):
    value = str(raw).strip()
    if DIGITS.fullmatch(value) and 1 <= int(value) <= MAX_COUNT:
        return int(value)
    return None


def score_round(room):
    total = room["currentPrompt"]["exactTotal"]
    exact = [p for p in room["players"] if parse_guess(p["answer"]) == total]
    fastest = min(exact, key=lambda p: p["answeredAtMs"], default=None)
    for player in room["players"]:
        guess = parse_guess(player["answer"])
        delta = 3 if guess == total else int(guess is not None and abs(guess - total) == 1)
        bonus = player is fastest
        player["lastSpeedBonus"] = bonus
        player["lastDelta"] = delta + bonus
        player["score"] += player["lastDelta"]


def public_puzzle(puzzle, writing):
    if puzzle is None or not writing:
        return puzzle
    return {"difficulty": puzzle["difficulty"], "faces": puzzle["faces"]}
