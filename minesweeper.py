"""
Minesweeper — play on A4 paper with the GRBL stylus arm.

The arm draws the grid at the start, then draws numbers (0-8) as you
reveal cells.  Hit a mine and the arm marks every mine with *.

Standalone script — only depends on pyserial.

Usage:
    uv run python minesweeper.py [PORT] [-y] [--mines N]
"""

import argparse
import math
import random
import sys
import time
from collections import deque

import serial
import serial.tools.list_ports

# ─── Layout constants (mm) ──────────────────────────────────────
GRID_N = 10          # 10×10 board
CELL = 15.0          # cell size in mm
GRID_SIZE = GRID_N * CELL  # 150mm
MARGIN = 10.0        # space for labels outside the grid
CHAR_W = 4.0         # stroke font character width
CHAR_H = 6.0         # stroke font character height
DRAW_SPEED = 3000    # mm/min for drawing lines
MOVE_SPEED = 8000    # mm/min for rapid moves
Z_SPEED = 6000       # mm/min for Z moves
Z_UP = 0.0           # pen up position

MINES_DEFAULT = 15   # default number of mines

# Grid origin (top-left corner of the grid) offset from arm origin
GRID_OX = MARGIN + CHAR_W + 3  # ~17mm from arm origin X
GRID_OY = MARGIN + CHAR_H + 3  # ~19mm from arm origin Y

# ─── Stroke font ────────────────────────────────────────────────
# Each character is a list of polylines. Each polyline is a list of
# (x, y) offsets relative to the character's top-left corner.
# Character cell: CHAR_W × CHAR_H (4mm × 6mm)

STROKE_FONT = {
    'A': [[(0, 6), (0, 2), (2, 0), (4, 2), (4, 6)], [(0, 4), (4, 4)]],
    'B': [[(0, 6), (0, 0), (3, 0), (4, 1), (3, 3), (0, 3)], [(0, 3), (3, 3), (4, 4.5), (3, 6), (0, 6)]],
    'C': [[(4, 1), (3, 0), (1, 0), (0, 1), (0, 5), (1, 6), (3, 6), (4, 5)]],
    'D': [[(0, 0), (0, 6), (3, 6), (4, 4.5), (4, 1.5), (3, 0), (0, 0)]],
    'E': [[(4, 0), (0, 0), (0, 6), (4, 6)], [(0, 3), (3, 3)]],
    'F': [[(4, 0), (0, 0), (0, 6)], [(0, 3), (3, 3)]],
    'G': [[(4, 1), (3, 0), (1, 0), (0, 1), (0, 5), (1, 6), (3, 6), (4, 5), (4, 3), (2, 3)]],
    'H': [[(0, 0), (0, 6)], [(4, 0), (4, 6)], [(0, 3), (4, 3)]],
    'I': [[(1, 0), (3, 0)], [(2, 0), (2, 6)], [(1, 6), (3, 6)]],
    'J': [[(1, 0), (4, 0)], [(3, 0), (3, 5), (2, 6), (1, 5)]],
    '0': [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0)]],
    '1': [[(1, 1), (2, 0), (2, 6)], [(1, 6), (3, 6)]],
    '2': [[(0, 1), (1, 0), (3, 0), (4, 1), (4, 2), (0, 6), (4, 6)]],
    '3': [[(0, 1), (1, 0), (3, 0), (4, 1), (3, 3), (4, 4.5), (3, 6), (1, 6), (0, 5)], [(2, 3), (3, 3)]],
    '4': [[(0, 0), (0, 3), (4, 3)], [(4, 0), (4, 6)]],
    '5': [[(4, 0), (0, 0), (0, 3), (3, 3), (4, 4), (4, 5), (3, 6), (1, 6), (0, 5)]],
    '6': [[(3, 0), (1, 0), (0, 1), (0, 5), (1, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)]],
    '7': [[(0, 0), (4, 0), (2, 6)]],
    '8': [[(1, 0), (3, 0), (4, 1), (3, 3), (1, 3), (0, 4.5), (1, 6), (3, 6), (4, 4.5), (3, 3)],
          [(1, 3), (0, 1), (1, 0)]],
    '9': [[(4, 3), (1, 3), (0, 2), (0, 1), (1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6)]],
    '*': [[(0, 3), (4, 3)], [(2, 0), (2, 6)],
          [(0.5, 0.5), (3.5, 5.5)], [(3.5, 0.5), (0.5, 5.5)]],
}


# ─── GRBL serial helpers ────────────────────────────────────────

_SKIP_KEYWORDS = {"bluetooth", "bt-", "debug", "wlan", "wifi", "airpods"}
_LIKELY_KEYWORDS = {"ch340", "cp210", "ftdi", "usbserial", "usbmodem", "wch", "serial"}


def detect_grbl() -> str | None:
    """Scan serial ports for a GRBL device, return port path or None."""
    all_ports = serial.tools.list_ports.comports()
    ports = sorted(
        [p for p in all_ports
         if not any(kw in (p.device + " " + (p.description or "")).lower()
                    for kw in _SKIP_KEYWORDS)],
        key=lambda p: (
            0 if any(kw in (p.device + " " + (p.description or "")).lower()
                     for kw in _LIKELY_KEYWORDS) else 50,
            p.device,
        ),
    )
    for port_info in ports:
        try:
            with serial.Serial(port_info.device, 115200, timeout=2) as ser:
                time.sleep(2)
                ser.reset_input_buffer()
                ser.write(b'$I\r\n')
                time.sleep(0.5)
                resp = ser.read(ser.in_waiting or 256).decode('utf-8', errors='ignore')
                if 'grbl' in resp.lower() or '[VER:' in resp:
                    return port_info.device
        except (serial.SerialException, OSError):
            pass
    return None


def grbl_send(ser: serial.Serial, cmd: str):
    """Send a G-code command and wait for 'ok'."""
    ser.write((cmd + '\r\n').encode())
    retries = 0
    while True:
        line = ser.readline().decode('utf-8', errors='ignore').strip()
        if line:
            retries = 0
        else:
            retries += 1
            if retries > 3:
                raise RuntimeError(f'GRBL not responding, command: {cmd}')
            continue
        if line == 'ok':
            return
        if line.startswith('error'):
            raise RuntimeError(f'GRBL error: {line}  command: {cmd}')
        if line.startswith('ALARM'):
            raise RuntimeError(f'GRBL alarm: {line}')


def grbl_wait_idle(ser: serial.Serial, timeout: float = 10):
    """Poll until GRBL reports Idle."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        ser.write(b'?')
        time.sleep(0.1)
        resp = ser.read(ser.in_waiting or 64).decode('utf-8', errors='ignore')
        if 'Idle' in resp:
            return
        time.sleep(0.1)
    raise RuntimeError(f'Arm not idle after {timeout}s')


def grbl_setup(ser: serial.Serial):
    """Initialize GRBL: read startup, set origin/units/mode."""
    time.sleep(0.5)
    ser.read(ser.in_waiting or 256)  # consume startup message

    grbl_send(ser, '$I')

    # Check for alarm
    ser.write(b'?')
    time.sleep(0.1)
    status = ser.read(ser.in_waiting or 64).decode('utf-8', errors='ignore')
    if 'Alarm' in status:
        grbl_send(ser, '$X')

    grbl_send(ser, 'G21')                   # mm units
    grbl_send(ser, 'G90')                   # absolute mode
    grbl_send(ser, 'F8000')                 # default feed rate
    grbl_send(ser, '$1=250')                # motor idle delay


# ─── Grid-to-GRBL coordinate transform ───────────────────────────
TRANSFORM = [0, -1, 1, 0]


def grid_to_grbl(x: float, y: float) -> tuple[float, float]:
    """Convert grid coordinates to GRBL coordinates."""
    bx = TRANSFORM[0] * x + TRANSFORM[1] * y
    by = TRANSFORM[2] * x + TRANSFORM[3] * y
    return bx, by


# ─── Arm motion commands ─────────────────────────────────────────

def fast_move(ser: serial.Serial, x: float, y: float):
    bx, by = grid_to_grbl(x, y)
    grbl_send(ser, f'G0 X{bx:.3f}Y{by:.3f}F{MOVE_SPEED}')


def linear_move(ser: serial.Serial, x: float, y: float, z: float = None):
    bx, by = grid_to_grbl(x, y)
    if z is not None:
        grbl_send(ser, f'G1 X{bx:.3f}Y{by:.3f}Z{z:.3f}F{DRAW_SPEED}')
    else:
        grbl_send(ser, f'G1 X{bx:.3f}Y{by:.3f}F{DRAW_SPEED}')


def pen_down(ser: serial.Serial, z_down: float):
    grbl_send(ser, f'G1G90 Z{z_down}F{Z_SPEED}')


def pen_up(ser: serial.Serial):
    grbl_send(ser, f'G1G90 Z{Z_UP}F{Z_SPEED}')


def set_origin(ser: serial.Serial):
    grbl_send(ser, 'G92 X0.0 Y0.0 Z0')


# ─── Drawing primitives ─────────────────────────────────────────

def draw_line(ser: serial.Serial, z_down: float,
              x1: float, y1: float, x2: float, y2: float):
    """Move to (x1,y1), pen down, draw to (x2,y2), pen up."""
    fast_move(ser, x1, y1)
    grbl_wait_idle(ser)
    pen_down(ser, z_down)
    linear_move(ser, x2, y2, z=z_down)
    pen_up(ser)
    grbl_wait_idle(ser)


def draw_polyline(ser: serial.Serial, z_down: float,
                  points: list[tuple[float, float]]):
    """Draw a connected series of line segments (single pen-down stroke)."""
    if len(points) < 2:
        return
    fast_move(ser, points[0][0], points[0][1])
    grbl_wait_idle(ser)
    pen_down(ser, z_down)
    for x, y in points[1:]:
        linear_move(ser, x, y, z=z_down)
    pen_up(ser)
    grbl_wait_idle(ser)


def draw_char(ser: serial.Serial, z_down: float,
              char: str, ox: float, oy: float):
    """Draw a character at position (ox, oy) using stroke font."""
    polylines = STROKE_FONT.get(char)
    if not polylines:
        return
    for poly in polylines:
        scaled = [
            (ox + px / 4.0 * CHAR_W, oy + py / 6.0 * CHAR_H)
            for px, py in poly
        ]
        draw_polyline(ser, z_down, scaled)


# ─── Grid and cell drawing ───────────────────────────────────────

def draw_grid(ser: serial.Serial, z_down: float):
    """Draw the 10×10 grid with row (A-J) and column (0-9) labels."""
    print("Drawing grid...")

    total_steps = 22 + 20  # 11+11 lines + 10+10 labels
    step = 0

    # 11 horizontal lines
    for i in range(GRID_N + 1):
        step += 1
        print(f"\r  Drawing grid... [{step}/{total_steps}]", end="", flush=True)
        y = GRID_OY + i * CELL
        draw_line(ser, z_down, GRID_OX, y, GRID_OX + GRID_SIZE, y)

    # 11 vertical lines
    for j in range(GRID_N + 1):
        step += 1
        print(f"\r  Drawing grid... [{step}/{total_steps}]", end="", flush=True)
        x = GRID_OX + j * CELL
        draw_line(ser, z_down, x, GRID_OY, x, GRID_OY + GRID_SIZE)

    # Row labels (A-J) to the left of the grid
    for i in range(GRID_N):
        step += 1
        print(f"\r  Drawing labels... [{step}/{total_steps}]", end="", flush=True)
        char = chr(ord('A') + i)
        label_x = GRID_OX - CHAR_W - 2
        label_y = GRID_OY + i * CELL + (CELL - CHAR_H) / 2
        draw_char(ser, z_down, char, label_x, label_y)

    # Column labels (0-9) above the grid
    for j in range(GRID_N):
        step += 1
        print(f"\r  Drawing labels... [{step}/{total_steps}]", end="", flush=True)
        char = str(j)
        label_x = GRID_OX + j * CELL + (CELL - CHAR_W) / 2
        label_y = GRID_OY - CHAR_H - 2
        draw_char(ser, z_down, char, label_x, label_y)

    print()  # newline after progress

    # Return pen to origin area
    fast_move(ser, 0, 0)
    grbl_wait_idle(ser)
    print("Grid complete!")


def draw_number(ser: serial.Serial, z_down: float, row: int, col: int,
                number: int):
    """Draw a digit (0-8) centered in the given cell."""
    ox = GRID_OX + col * CELL + (CELL - CHAR_W) / 2
    oy = GRID_OY + row * CELL + (CELL - CHAR_H) / 2
    draw_char(ser, z_down, str(number), ox, oy)


def draw_mine(ser: serial.Serial, z_down: float, row: int, col: int):
    """Draw a bomb shape in the given cell: circle body + radiating spikes."""
    cx = GRID_OX + col * CELL + CELL / 2
    cy = GRID_OY + row * CELL + CELL / 2
    body_r = CELL * 0.22   # circle radius (~3.3mm)
    spike_in = CELL * 0.28  # spike starts just outside body
    spike_out = CELL * 0.42 # spike ends near cell edge

    # Circle body (12-sided polygon)
    n_sides = 12
    body_pts = []
    for i in range(n_sides + 1):
        angle = 2 * math.pi * i / n_sides
        body_pts.append((cx + body_r * math.cos(angle),
                         cy + body_r * math.sin(angle)))
    draw_polyline(ser, z_down, body_pts)

    # 8 radiating spikes (every 45 degrees)
    for i in range(8):
        angle = 2 * math.pi * i / 8
        x0 = cx + spike_in * math.cos(angle)
        y0 = cy + spike_in * math.sin(angle)
        x1 = cx + spike_out * math.cos(angle)
        y1 = cy + spike_out * math.sin(angle)
        draw_line(ser, z_down, x0, y0, x1, y1)


# ─── Game logic ──────────────────────────────────────────────────

def make_board(num_mines: int, safe_row: int, safe_col: int):
    """Create mine field and neighbor counts.

    Mines are placed randomly, avoiding the 3×3 area around the first
    click so the first reveal is always safe.
    Returns (mines: bool[][], counts: int[][]).
    """
    # Determine safe zone (3×3 around first click)
    safe = set()
    for dr in range(-1, 2):
        for dc in range(-1, 2):
            r, c = safe_row + dr, safe_col + dc
            if 0 <= r < GRID_N and 0 <= c < GRID_N:
                safe.add((r, c))

    candidates = [(r, c) for r in range(GRID_N) for c in range(GRID_N)
                  if (r, c) not in safe]
    chosen = random.sample(candidates, min(num_mines, len(candidates)))

    mines = [[False] * GRID_N for _ in range(GRID_N)]
    for r, c in chosen:
        mines[r][c] = True

    # Compute neighbor counts
    counts = [[0] * GRID_N for _ in range(GRID_N)]
    for r in range(GRID_N):
        for c in range(GRID_N):
            if mines[r][c]:
                continue
            n = 0
            for dr in range(-1, 2):
                for dc in range(-1, 2):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < GRID_N and 0 <= nc < GRID_N and mines[nr][nc]:
                        n += 1
            counts[r][c] = n

    return mines, counts


def flood_reveal(counts: list, revealed: list,
                 row: int, col: int) -> list[tuple[int, int]]:
    """BFS flood fill from (row, col).

    Expands through 0-count cells, stops at numbered cells (but reveals
    them too).  Returns list of newly revealed (row, col).
    """
    if revealed[row][col]:
        return []

    newly = []
    queue = deque([(row, col)])
    revealed[row][col] = True
    newly.append((row, col))

    while queue:
        r, c = queue.popleft()
        if counts[r][c] != 0:
            continue  # numbered cell — don't expand further
        for dr in range(-1, 2):
            for dc in range(-1, 2):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = r + dr, c + dc
                if (0 <= nr < GRID_N and 0 <= nc < GRID_N
                        and not revealed[nr][nc]):
                    revealed[nr][nc] = True
                    newly.append((nr, nc))
                    queue.append((nr, nc))

    return newly


def check_win(revealed: list, mines: list) -> bool:
    """True when every non-mine cell has been revealed."""
    for r in range(GRID_N):
        for c in range(GRID_N):
            if not mines[r][c] and not revealed[r][c]:
                return False
    return True


# ─── Terminal display ────────────────────────────────────────────

def print_board(revealed: list, counts: list, num_mines: int,
                mines: list = None, game_over: bool = False,
                hit_cell: tuple[int, int] | None = None):
    print()
    print("    " + "  ".join(str(j) for j in range(GRID_N)))
    print("   " + "---" * GRID_N)
    for i in range(GRID_N):
        row_label = chr(ord('A') + i)
        cells = []
        for j in range(GRID_N):
            if game_over and mines is not None and mines[i][j]:
                if hit_cell and (i, j) == hit_cell:
                    cells.append('X')  # the mine you hit
                else:
                    cells.append('*')
            elif not revealed[i][j]:
                cells.append('#')
            else:
                cells.append(str(counts[i][j]))
        print(f" {row_label} | " + "  ".join(cells))
    revealed_count = sum(revealed[r][c] for r in range(GRID_N)
                         for c in range(GRID_N))
    safe_total = GRID_N * GRID_N - num_mines
    print(f"\n  Mines: {num_mines}  |  Revealed: {revealed_count}/{safe_total}")
    print()


# ─── Input parsing ───────────────────────────────────────────────

def parse_input(s: str) -> tuple[int, int] | None:
    """Parse user input like 'A7' or 'a7' → (row, col) or None."""
    s = s.strip().upper()
    if len(s) < 2 or len(s) > 3:
        return None
    row_ch = s[0]
    col_str = s[1:]
    if not ('A' <= row_ch <= 'J'):
        return None
    try:
        col = int(col_str)
    except ValueError:
        return None
    if not (0 <= col <= 9):
        return None
    return (ord(row_ch) - ord('A'), col)


# ─── Main ────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Minesweeper — GRBL Stylus Edition")
    parser.add_argument('port', nargs='?', default=None,
                        help="Serial port (auto-detect if omitted)")
    parser.add_argument('-y', '--yes', action='store_true',
                        help="Auto-confirm all prompts until gameplay starts")
    parser.add_argument('--mines', type=int, default=MINES_DEFAULT,
                        help=f"Number of mines (default {MINES_DEFAULT})")
    args = parser.parse_args()

    auto_yes = args.yes
    num_mines = args.mines

    if num_mines >= GRID_N * GRID_N - 9:
        print(f"ERROR: Too many mines ({num_mines}) for a {GRID_N}×{GRID_N} board.")
        sys.exit(1)

    print("=" * 50)
    print("  Minesweeper — GRBL Stylus Edition")
    print("=" * 50)
    print()
    print("Instructions:")
    print("  1. Place A4 paper under the stylus arm")
    print("  2. Position the stylus at the paper corner")
    print("  3. Reveal cells — the arm draws the number")
    print(f"  4. Avoid the {num_mines} hidden mines!")
    print()

    # Connect
    port = args.port
    if port is None:
        print("Scanning for GRBL device...")
        port = detect_grbl()
        if port is None:
            print("ERROR: No GRBL device found. Specify port: minesweeper.py /dev/ttyUSB0")
            sys.exit(1)

    print(f"Connecting to {port}...")
    ser = serial.Serial(port, 115200, timeout=3)
    try:
        time.sleep(2)
        ser.reset_input_buffer()
        grbl_setup(ser)
        print(f"Connected on {port}")

        # Set origin at paper corner
        if auto_yes:
            print("(-y) Skipping stylus positioning confirm.")
        else:
            input("Position the stylus at the paper corner, press Enter...")
        set_origin(ser)
        print("Origin set.")

        # ─── Z calibration ────────────────────────────────────────
        z_down = 10.0

        if auto_yes:
            print(f"(-y) Using default Z_DOWN={z_down} mm, skipping calibration.")
        else:
            print("\n--- Z calibration ---")
            print("  Z_DOWN = how far to lower pen to touch paper (positive = down)")

            test_n = 0
            while True:
                z_input = input(f"\nEnter Z_DOWN in mm (default {z_down}, positive = down): ").strip()
                if z_input:
                    try:
                        z_down = float(z_input)
                    except ValueError:
                        print("Not a number, keeping previous value.")

                # Draw test mark in top-left corner margin
                test_m = 2.0
                tx = 1 + (test_n % 2) * 5
                ty = 1 + (test_n // 2) * 5
                print(f"Z_DOWN={z_down} — drawing test mark...")
                draw_line(ser, z_down, tx, ty, tx + test_m, ty + test_m)
                draw_line(ser, z_down, tx + test_m, ty, tx, ty + test_m)
                fast_move(ser, 0, 0)
                grbl_wait_idle(ser)
                test_n += 1
                ok = input("Did the pen mark the paper? [Y/n] or enter new Z value: ").strip()
                if ok.lower() in ('', 'y', 'yes'):
                    break
                try:
                    z_down = float(ok)
                except ValueError:
                    pass  # typed 'n' — loop re-prompts

            print(f"\nZ_DOWN confirmed: {z_down} mm")
            input("Press Enter to draw the grid...")

        draw_grid(ser, z_down)

        # ─── Game state ───────────────────────────────────────────
        revealed = [[False] * GRID_N for _ in range(GRID_N)]
        dummy_counts = [[0] * GRID_N for _ in range(GRID_N)]
        mines = None
        counts = None
        first_move = True
        move_count = 0

        print_board(revealed, dummy_counts, num_mines)

        while True:
            raw = input("Reveal a cell (e.g. A3), or 'q' to quit: ").strip()
            if raw.lower() == 'q':
                print("Thanks for playing!")
                return

            pos = parse_input(raw)
            if pos is None:
                print("Invalid format. Use letter + number, e.g. A3, C7")
                continue
            r, c = pos

            if revealed[r][c]:
                print("Already revealed. Try another cell.")
                continue

            move_count += 1

            # First move — place mines (safe zone around first click)
            if first_move:
                mines, counts = make_board(num_mines, r, c)
                first_move = False

            # Hit a mine?
            if mines[r][c]:
                cell_name = chr(ord('A') + r) + str(c)
                print(f"\nBOOM! You hit a mine at {cell_name}!")
                print("Drawing all mines...", flush=True)
                mine_cells = sorted(
                    [(mr, mc) for mr in range(GRID_N) for mc in range(GRID_N)
                     if mines[mr][mc]])
                for i, (mr, mc) in enumerate(mine_cells):
                    print(f"\r  Drawing mines... [{i + 1}/{len(mine_cells)}]",
                          end="", flush=True)
                    draw_mine(ser, z_down, mr, mc)
                print()
                fast_move(ser, 0, 0)
                grbl_wait_idle(ser)
                print_board(revealed, counts, num_mines, mines=mines,
                            game_over=True, hit_cell=(r, c))
                print("Game over!")
                return

            # Safe — flood fill reveal
            newly = flood_reveal(counts, revealed, r, c)
            newly.sort()  # row-major order for efficient arm travel

            if len(newly) > 1:
                print(f"Cascade! {len(newly)} cells revealed.")

            if newly:
                print(f"Drawing revealed cells...", flush=True)
                for i, (nr, nc) in enumerate(newly):
                    print(f"\r  Drawing... [{i + 1}/{len(newly)}]",
                          end="", flush=True)
                    draw_number(ser, z_down, nr, nc, counts[nr][nc])
                print()
                fast_move(ser, 0, 0)
                grbl_wait_idle(ser)

            print_board(revealed, counts, num_mines, mines=mines)

            if check_win(revealed, mines):
                print(f"Congratulations! You cleared the minefield in {move_count} moves!")
                return

    finally:
        try:
            pen_up(ser)
            fast_move(ser, 0, 0)
            grbl_wait_idle(ser)
        except Exception:
            pass
        ser.close()
        print("Arm disconnected.")


if __name__ == "__main__":
    main()
