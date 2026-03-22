"""
Five in a Row (Gomoku) — play against the GRBL stylus arm on A4 paper.

The arm draws X marks; you draw circles (O) by hand.
Standalone script — only depends on pyserial, no physiclaw imports.

Usage:
    uv run python scripts/gomoku.py [PORT]

    To find the port on macOS, run:
        ls /dev/cu.usb*
    The port is typically /dev/cu.usbserial-* or /dev/cu.usbmodem-*
"""

import argparse
import math
import sys
import time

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

# Grid origin (top-left corner of the grid) offset from arm origin
GRID_OX = MARGIN + CHAR_W + 3  # ~17mm from arm origin X
GRID_OY = MARGIN + CHAR_H + 3  # ~19mm from arm origin Y

# X mark margin from cell edges
X_MARGIN = 3.0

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
    'Q': [[(1, 0), (3, 0), (4, 1), (4, 4), (3, 5), (3.5, 6)], [(3, 5), (1, 5), (0, 4), (0, 1), (1, 0)], [(2.5, 4), (4, 6)]],
    'U': [[(0, 0), (0, 5), (1, 6), (3, 6), (4, 5), (4, 0)]],
    'W': [[(0, 0), (1, 6), (2, 3), (3, 6), (4, 0)]],
    'Z': [[(0, 0), (4, 0), (0, 6), (4, 6)]],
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
}

# Chinese stroke font — each character in 8×8 coordinate system, scaled to CHAR_CN size
CHAR_CN = 10.0   # Chinese character cell size (mm)
CHAR_CN_GAP = 3.0  # gap between Chinese characters

# Chinese stroke font — from makemeahanzi median data (1024×1024 coord system)
# Converted to normalized 0-1 range for scaling. Y is flipped (original Y goes up).
# Each stroke is a polyline (pen-down segment).

def _convert_medians(medians_raw):
    """Convert makemeahanzi medians (1024×1024, Y-up) to normalized (0-1, Y-down)."""
    result = []
    for stroke in medians_raw:
        poly = []
        for x, y in stroke:
            poly.append((x / 1024.0, (900 - y) / 1024.0))
        result.append(poly)
    return result


STROKE_FONT_CN = {
    '乔': _convert_medians([
        [[663,768],[596,785],[497,739],[415,712],[380,708],[371,700],[327,696],[301,686]],
        [[220,553],[255,544],[288,544],[709,609],[781,601]],
        [[462,699],[488,674],[484,663],[426,536],[367,453],[310,391],[258,348],[185,298],[100,255]],
        [[551,558],[575,549],[732,387],[805,329],[873,315],[976,304]],
        [[362,356],[397,316],[371,173],[338,101],[319,77],[283,46],[246,28]],
        [[580,403],[597,388],[611,359],[605,41],[617,-37]],
    ]),
    '子': _convert_medians([
        [[294,711],[355,686],[462,717],[620,752],[658,752],[675,732],[681,708],[549,578],[536,574]],
        [[472,588],[516,549],[530,478],[550,263],[549,179],[537,99],[523,64],[505,42],[490,34],[383,79],[368,91],[353,93]],
        [[119,405],[142,394],[186,386],[410,420],[826,459],[855,457],[916,439],[937,422]],
    ]),
    '兮': _convert_medians([
        [[340,688],[354,666],[360,639],[280,522],[180,432],[86,378]],
        [[490,806],[535,790],[561,766],[649,641],[716,560],[798,489],[874,473],[989,463]],
        [[311,467],[368,461],[568,501],[609,506],[650,500]],
        [[425,448],[451,421],[394,322],[390,294],[416,287],[531,315],[573,316],[610,289],[611,244],[598,176],[567,95],[537,49],[511,25],[499,19],[391,76]],
    ]),
    '加': _convert_medians([
        [[119,464],[162,452],[186,455],[477,521],[506,508],[517,494],[487,270],[458,158],[433,105],[412,83],[393,73],[299,127]],
        [[312,766],[349,741],[371,707],[332,474],[304,366],[248,233],[206,164],[128,79],[87,49],[51,33]],
        [[586,458],[610,435],[620,414],[653,112]],
        [[645,450],[656,441],[687,443],[830,478],[855,469],[887,438],[842,245],[812,220]],
        [[677,159],[694,175],[801,190],[854,190],[883,181]],
    ]),
    '油': _convert_medians([
        [[210,723],[292,669],[316,629]],
        [[126,504],[205,454],[234,421]],
        [[193,7],[178,47],[175,92],[199,132],[302,354]],
        [[329,483],[366,449],[379,419],[412,170],[431,105]],
        [[397,465],[422,450],[606,478],[773,516],[808,514],[832,497],[848,478],[829,327],[806,182],[799,155],[776,118],[775,59]],
        [[465,305],[536,301],[684,333],[720,332]],
        [[540,789],[595,744],[598,704],[590,212],[588,191],[571,171]],
        [[451,115],[463,130],[527,141],[685,163],[723,166],[748,161]],
    ]),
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
# Machine: GRBL X+ = user y-, GRBL Y+ = user x+
# Grid coords: x+ = user x+ (rightward), y+ = user y+ (downward)
# GRBL_X = grid_x * T[0] + grid_y * T[1]
# GRBL_Y = grid_x * T[2] + grid_y * T[3]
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
    linear_move(ser, x2, y2, z=z_down)  # keep Z active during draw
    pen_up(ser)                          # no wait_idle before — GRBL buffers in order,
    grbl_wait_idle(ser)                  # so pen lifts immediately after line ends


def draw_polyline(ser: serial.Serial, z_down: float,
                  points: list[tuple[float, float]]):
    """Draw a connected series of line segments (single pen-down stroke)."""
    if len(points) < 2:
        return
    fast_move(ser, points[0][0], points[0][1])
    grbl_wait_idle(ser)
    pen_down(ser, z_down)
    for x, y in points[1:]:
        linear_move(ser, x, y, z=z_down)  # keep Z active
    pen_up(ser)                            # no wait_idle — buffers right after last segment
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


def draw_char_cn(ser: serial.Serial, z_down: float,
                 char: str, ox: float, oy: float):
    """Draw a Chinese character at position (ox, oy) using stroke font."""
    polylines = STROKE_FONT_CN.get(char)
    if not polylines:
        return
    for poly in polylines:
        scaled = [
            (ox + px * CHAR_CN, oy + py * CHAR_CN)
            for px, py in poly
        ]
        draw_polyline(ser, z_down, scaled)


def draw_chinese_text(ser: serial.Serial, z_down: float, text: str,
                      ox: float, oy: float):
    """Draw a string of Chinese characters starting at (ox, oy)."""
    x = ox
    for ch in text:
        if ch == ' ':
            x += CHAR_CN_GAP
            continue
        draw_char_cn(ser, z_down, ch, x, oy)
        x += CHAR_CN + CHAR_CN_GAP


# ─── Grid and marks ─────────────────────────────────────────────

def draw_grid(ser: serial.Serial, z_down: float, cheerup: bool = False):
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

    # Title "WU ZI QI" centered above the column labels
    print(f"\r  Drawing title...", end="", flush=True)
    title = "WU ZI QI"
    title_gap = 2.0  # gap between characters
    # Count non-space chars for width calc
    n_chars = sum(1 for ch in title if ch != ' ')
    n_spaces = sum(1 for ch in title if ch == ' ')
    title_width = n_chars * CHAR_W + (n_chars - 1) * title_gap + n_spaces * (title_gap + 2)
    title_x = GRID_OX + (GRID_SIZE - title_width) / 2
    title_y = GRID_OY - CHAR_H - 2 - CHAR_H - 3  # above column labels
    x = title_x
    for ch in title:
        if ch == ' ':
            x += title_gap + 2
            continue
        draw_char(ser, z_down, ch, x, title_y)
        x += CHAR_W + title_gap

    print()  # newline after progress

    if cheerup:
        # Draw "乔子兮 加油" below the grid
        print("  Drawing message...")
        msg_y = GRID_OY + GRID_SIZE + 5  # 5mm below the grid
        # Center the text under the grid
        text = "乔子兮 加油"
        text_width = 5 * CHAR_CN + 4 * CHAR_CN_GAP  # 5 chars + 4 gaps (space is just a gap)
        msg_x = GRID_OX + (GRID_SIZE - text_width) / 2
        draw_chinese_text(ser, z_down, text, msg_x, msg_y)

    # Return pen to origin area
    fast_move(ser, 0, 0)
    grbl_wait_idle(ser)
    print("Grid complete!")


def draw_x(ser: serial.Serial, z_down: float, row: int, col: int):
    """Draw an X mark in the given cell."""
    cx = GRID_OX + col * CELL + CELL / 2
    cy = GRID_OY + row * CELL + CELL / 2
    m = CELL / 2 - X_MARGIN

    # Diagonal 1: top-left to bottom-right
    draw_line(ser, z_down, cx - m, cy - m, cx + m, cy + m)
    # Diagonal 2: top-right to bottom-left
    draw_line(ser, z_down, cx + m, cy - m, cx - m, cy + m)

    # Return to origin so arm is out of the way for user's turn
    fast_move(ser, 0, 0)
    grbl_wait_idle(ser)


def draw_win_rect(ser: serial.Serial, z_down: float,
                  cells: list[tuple[int, int]]):
    """Draw a thin rectangle around the winning line of cells."""
    # Compute grid-space centers of first and last cell
    r0, c0 = cells[0]
    r1, c1 = cells[-1]
    x0 = GRID_OX + c0 * CELL + CELL / 2
    y0 = GRID_OY + r0 * CELL + CELL / 2
    x1 = GRID_OX + c1 * CELL + CELL / 2
    y1 = GRID_OY + r1 * CELL + CELL / 2

    # Direction vector along the line
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    if length < 0.001:
        return
    # Unit vectors: along the line and perpendicular
    ux, uy = dx / length, dy / length
    px, py = -uy, ux  # perpendicular

    # Rectangle dimensions
    half_long = length / 2 + CELL * 0.4   # extend a bit past end cells
    half_short = CELL * 0.2               # thin width (~3mm)

    # Center of the line
    mx = (x0 + x1) / 2
    my = (y0 + y1) / 2

    # Four corners
    corners = [
        (mx - ux * half_long + px * half_short,
         my - uy * half_long + py * half_short),
        (mx + ux * half_long + px * half_short,
         my + uy * half_long + py * half_short),
        (mx + ux * half_long - px * half_short,
         my + uy * half_long - py * half_short),
        (mx - ux * half_long - px * half_short,
         my - uy * half_long - py * half_short),
    ]
    # Close the rectangle
    corners.append(corners[0])

    draw_polyline(ser, z_down, corners)
    fast_move(ser, 0, 0)
    grbl_wait_idle(ser)


# ─── Board logic ─────────────────────────────────────────────────

def make_board():
    return [[None] * GRID_N for _ in range(GRID_N)]


def print_board(board):
    print()
    print("    " + "  ".join(str(j) for j in range(GRID_N)))
    print("   " + "---" * GRID_N)
    for i in range(GRID_N):
        row_label = chr(ord('A') + i)
        cells = [board[i][j] if board[i][j] else '.' for j in range(GRID_N)]
        print(f" {row_label} | " + "  ".join(cells))
    print()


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


def check_win(board, row: int, col: int, player: str) -> bool:
    directions = [(0, 1), (1, 0), (1, 1), (1, -1)]
    for dr, dc in directions:
        count = 1
        r, c = row + dr, col + dc
        while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
            count += 1
            r += dr
            c += dc
        r, c = row - dr, col - dc
        while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
            count += 1
            r -= dr
            c -= dc
        if count >= 5:
            return True
    return False


def find_win_line(board, row: int, col: int, player: str) -> list[tuple[int, int]] | None:
    """Return the list of (row, col) cells forming a winning line, or None."""
    directions = [(0, 1), (1, 0), (1, 1), (1, -1)]
    for dr, dc in directions:
        cells = [(row, col)]
        r, c = row + dr, col + dc
        while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
            cells.append((r, c))
            r += dr
            c += dc
        r, c = row - dr, col - dc
        while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
            cells.append((r, c))
            r -= dr
            c -= dc
        if len(cells) >= 5:
            # Sort along the direction so cells[0]..cells[-1] are in order
            cells.sort(key=lambda rc: rc[0] * dc - rc[1] * dr)
            return cells
    return None


def is_full(board) -> bool:
    return all(board[i][j] is not None for i in range(GRID_N) for j in range(GRID_N))


# ─── AI (minimax with alpha-beta pruning) ───────────────────────

AI_DEPTH = 8          # search depth (plies)
MAX_CANDIDATES = 12   # max moves to consider per level
AI_TIME_LIMIT = 15.0  # seconds — skip next depth if predicted to exceed

DIRECTIONS = [(0, 1), (1, 0), (1, 1), (1, -1)]


def _line_score(count: int, open_ends: int) -> int:
    """Score a single line pattern (count consecutive + open ends)."""
    if count >= 5:
        return 1000000
    if count == 4:
        if open_ends == 2:
            return 100000   # open four — unstoppable
        if open_ends == 1:
            return 10000    # half-open four — must block
        return 0
    if count == 3:
        if open_ends == 2:
            return 5000     # open three — forces response
        if open_ends == 1:
            return 500      # half-open three
        return 0
    if count == 2:
        if open_ends == 2:
            return 200      # open two
        if open_ends == 1:
            return 30       # half-open two
        return 0
    if count == 1:
        if open_ends == 2:
            return 20       # open one (potential)
        if open_ends == 1:
            return 5
        return 0
    return 0


def _scan_line(board, row: int, col: int, dr: int, dc: int, player: str):
    """Count consecutive pieces and open ends for `player` through (row, col)."""
    count = 1  # the piece at (row, col)
    open_ends = 0

    # Forward
    r, c = row + dr, col + dc
    while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
        count += 1
        r += dr
        c += dc
    if 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] is None:
        open_ends += 1

    # Backward
    r, c = row - dr, col - dc
    while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
        count += 1
        r -= dr
        c -= dc
    if 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] is None:
        open_ends += 1

    return count, open_ends


def _check_win_at(board, row: int, col: int, player: str) -> bool:
    """Check if `player` has 5+ in a row through (row, col). Fast."""
    for dr, dc in DIRECTIONS:
        count = 1
        r, c = row + dr, col + dc
        while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
            count += 1
            r += dr
            c += dc
        r, c = row - dr, col - dc
        while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
            count += 1
            r -= dr
            c -= dc
        if count >= 5:
            return True
    return False


def _evaluate_board(board) -> int:
    """Static evaluation from AI ('X') perspective.

    Scores each line pattern, then adds large bonuses for double threats
    (e.g. two open-threes = forced win since opponent can only block one).
    """
    score = 0
    visited_x = set()
    visited_o = set()
    # Threat counters per player: [open_4, half_open_4, open_3]
    threats_x = [0, 0, 0]
    threats_o = [0, 0, 0]

    for i in range(GRID_N):
        for j in range(GRID_N):
            if board[i][j] is None:
                continue
            player = board[i][j]
            visited = visited_x if player == 'X' else visited_o
            threats = threats_x if player == 'X' else threats_o
            for dr, dc in DIRECTIONS:
                key = (i, j, dr, dc)
                if key in visited:
                    continue
                count, open_ends = _scan_line(board, i, j, dr, dc, player)
                # Mark all pieces in this line as visited for this direction
                r, c = i, j
                while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
                    visited.add((r, c, dr, dc))
                    r += dr
                    c += dc
                r, c = i - dr, j - dc
                while 0 <= r < GRID_N and 0 <= c < GRID_N and board[r][c] == player:
                    visited.add((r, c, dr, dc))
                    r -= dr
                    c -= dc

                # Track threats for double-threat bonus
                if count == 4 and open_ends == 2:
                    threats[0] += 1
                elif count == 4 and open_ends == 1:
                    threats[1] += 1
                elif count == 3 and open_ends == 2:
                    threats[2] += 1

                s = _line_score(count, open_ends)
                if player == 'X':
                    score += s
                else:
                    score -= s

    # Double-threat bonuses — opponent can only block one at a time
    for threats, sign in [(threats_x, 1), (threats_o, -1)]:
        open_4, half_open_4, open_3 = threats
        if open_4 >= 1:
            score += sign * 90000    # open four is nearly a win
        if open_3 >= 2:
            score += sign * 50000    # two open threes = forced win
        if (open_4 + half_open_4) >= 1 and open_3 >= 1:
            score += sign * 40000    # four + open three = very strong

    return score


def _get_candidates(board) -> list[tuple[int, int]]:
    """Return empty cells near existing pieces (within 2 squares).
    These are the only moves worth considering."""
    candidates = set()
    has_piece = False
    for i in range(GRID_N):
        for j in range(GRID_N):
            if board[i][j] is not None:
                has_piece = True
                for di in range(-2, 3):
                    for dj in range(-2, 3):
                        ni, nj = i + di, j + dj
                        if (0 <= ni < GRID_N and 0 <= nj < GRID_N
                                and board[ni][nj] is None):
                            candidates.add((ni, nj))
    if not has_piece:
        return [(GRID_N // 2, GRID_N // 2)]
    return list(candidates)


def _quick_score(board, row: int, col: int) -> int:
    """Quick heuristic score for move ordering (higher = search first)."""
    score = 0
    for player in ('X', 'O'):
        board[row][col] = player
        for dr, dc in DIRECTIONS:
            count, open_ends = _scan_line(board, row, col, dr, dc, player)
            score += _line_score(count, open_ends)
        board[row][col] = None
    return score


def _minimax(board, depth: int, alpha: int, beta: int,
             is_maximizing: bool, last_row: int, last_col: int) -> int:
    """Minimax with alpha-beta pruning.
    Maximizing = AI ('X') turn, minimizing = user ('O') turn.
    last_row/last_col = the move that led to this state (for fast win check).
    """
    # Terminal checks — only need to check around the last move
    last_player = board[last_row][last_col]
    if last_player and _check_win_at(board, last_row, last_col, last_player):
        if last_player == 'X':
            return 1000000 + depth   # prefer faster wins
        else:
            return -1000000 - depth  # prefer slower losses
    if depth == 0:
        return _evaluate_board(board)

    candidates = _get_candidates(board)
    if not candidates:
        return 0  # draw

    # Order candidates by heuristic score for better pruning
    candidates.sort(key=lambda pos: _quick_score(board, pos[0], pos[1]),
                    reverse=True)
    candidates = candidates[:MAX_CANDIDATES]  # limit branching factor

    if is_maximizing:
        max_eval = -10000000
        for r, c in candidates:
            board[r][c] = 'X'
            val = _minimax(board, depth - 1, alpha, beta, False, r, c)
            board[r][c] = None
            max_eval = max(max_eval, val)
            alpha = max(alpha, val)
            if beta <= alpha:
                break
        return max_eval
    else:
        min_eval = 10000000
        for r, c in candidates:
            board[r][c] = 'O'
            val = _minimax(board, depth - 1, alpha, beta, True, r, c)
            board[r][c] = None
            min_eval = min(min_eval, val)
            beta = min(beta, val)
            if beta <= alpha:
                break
        return min_eval


def ai_move(board) -> tuple[int, int]:
    """Pick the best move for AI ('X') using iterative deepening + alpha-beta.

    Searches depth 2, 4, 6, 8 ... up to AI_DEPTH, stopping early if the
    time limit is reached.  Each deeper search reuses move ordering from
    the previous iteration for better pruning.
    """
    candidates = _get_candidates(board)
    if len(candidates) == 1:
        return candidates[0]

    # Check for immediate wins or must-blocks first
    for r, c in candidates:
        board[r][c] = 'X'
        if _check_win_at(board, r, c, 'X'):
            board[r][c] = None
            return (r, c)  # take the win
        board[r][c] = None
    for r, c in candidates:
        board[r][c] = 'O'
        if _check_win_at(board, r, c, 'O'):
            board[r][c] = None
            return (r, c)  # block the win
        board[r][c] = None

    # Initial ordering and limit
    candidates.sort(key=lambda pos: _quick_score(board, pos[0], pos[1]),
                    reverse=True)
    candidates = candidates[:MAX_CANDIDATES]

    best_pos = candidates[0]
    start_time = time.time()

    # Iterative deepening: 2, 4, 6, ... up to AI_DEPTH
    for depth in range(2, AI_DEPTH + 1, 2):
        elapsed = time.time() - start_time
        if elapsed > AI_TIME_LIMIT:
            break
        # Depth N+2 typically takes ~10× longer than depth N.
        # Skip if the previous iteration already used a significant chunk.
        if depth > 4 and elapsed * 10 > AI_TIME_LIMIT:
            break

        scored = []
        for r, c in candidates:
            board[r][c] = 'X'
            score = _minimax(board, depth - 1, -10000000, 10000000, False, r, c)
            board[r][c] = None
            scored.append((score, r, c))

        scored.sort(reverse=True)
        best_pos = (scored[0][1], scored[0][2])
        # Reorder candidates by this depth's scores for next iteration
        candidates = [(r, c) for _, r, c in scored]

        elapsed = time.time() - start_time
        print(f"  depth {depth}: best={chr(ord('A')+best_pos[0])}{best_pos[1]} "
              f"({elapsed:.1f}s)", flush=True)

        # Early exit if we found a forced win
        if scored[0][0] >= 900000:
            break

    return best_pos


# ─── Main ────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Gomoku — GRBL Stylus Edition")
    parser.add_argument('port', nargs='?', default=None, help="Serial port (auto-detect if omitted)")
    parser.add_argument('-y', '--yes', action='store_true',
                        help="Auto-confirm all prompts until gameplay starts")
    parser.add_argument('--cheerup', action='store_true',
                        help="Draw 乔子兮加油 message below the grid")
    args = parser.parse_args()

    auto_yes = args.yes

    print("=" * 50)
    print("  Five in a Row (Gomoku) — GRBL Stylus Edition")
    print("=" * 50)
    print()
    print("Instructions:")
    print("  1. Place A4 paper under the stylus arm")
    print("  2. Position the stylus at the paper corner")
    print("     (grid goes x+ right, y+ down from there)")
    print("  3. The arm draws X, you draw O with a pen")
    print()

    # Connect
    port = args.port
    if port is None:
        print("Scanning for GRBL device...")
        port = detect_grbl()
        if port is None:
            print("ERROR: No GRBL device found. Specify port: gomoku.py /dev/ttyUSB0")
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
        global Z_UP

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
        draw_grid(ser, z_down, cheerup=args.cheerup)

        # Game loop
        board = make_board()
        history = []  # list of (row, col, player) in order

        # Who goes first?
        if auto_yes:
            print("(-y) Defaulting: you go first.")
            ai_first = False
        else:
            first = input("Do you want to go first? [Y/n]: ").strip().lower()
            ai_first = first in ('n', 'no')

        if ai_first:
            # AI opens
            ai_r, ai_c = ai_move(board)
            board[ai_r][ai_c] = 'X'
            history.append((ai_r, ai_c, 'X'))
            cell_name = chr(ord('A') + ai_r) + str(ai_c)
            print(f"\nAI plays: {cell_name}")
            print("Drawing X...", flush=True)
            draw_x(ser, z_down, ai_r, ai_c)
            print("Done.")
            print_board(board)
            if auto_yes:
                print("(-y) Skipping ready confirm.")
            else:
                input("Your turn! Press Enter when ready...")
        else:
            print_board(board)

        while True:
            # --- User's turn ---
            while True:
                raw = input("Your move (e.g. A7), 'undo' to undo last, or 'q' to quit: ").strip()
                if raw.lower() == 'q':
                    print("Thanks for playing!")
                    return
                if raw.lower() == 'undo':
                    # Need at least a user move (O) to undo
                    user_moves = [h for h in history if h[2] == 'O']
                    if not user_moves:
                        print("Nothing to undo.")
                        continue
                    # Pop last AI move (X) if it exists, then last user move (O)
                    undone = 0
                    # Pop from end: last entry should be X (AI response), before that O (user)
                    while history and undone < 2:
                        ri, ci, _ = history.pop()
                        board[ri][ci] = None
                        undone += 1
                    print("Undone. (Note: ink on paper remains — cross out wrong marks)")
                    print_board(board)
                    continue

                pos = parse_input(raw)
                if pos is None:
                    print("Invalid format. Use letter + number, e.g. A7, C3")
                    continue
                r, c = pos
                if board[r][c] is not None:
                    print("That cell is occupied. Try again.")
                    continue
                break

            board[r][c] = 'O'
            history.append((r, c, 'O'))
            print_board(board)
            if check_win(board, r, c, 'O'):
                print("You win! Congratulations!")
                win_cells = find_win_line(board, r, c, 'O')
                if win_cells:
                    print("Drawing win highlight...", flush=True)
                    draw_win_rect(ser, z_down, win_cells)
                return
            if is_full(board):
                print("It's a draw!")
                return

            # --- AI's turn ---
            ai_r, ai_c = ai_move(board)
            board[ai_r][ai_c] = 'X'
            history.append((ai_r, ai_c, 'X'))
            cell_name = chr(ord('A') + ai_r) + str(ai_c)
            print(f"\nAI plays: {cell_name}")
            print("Drawing X...", flush=True)

            draw_x(ser, z_down, ai_r, ai_c)
            print("Done.")

            if check_win(board, ai_r, ai_c, 'X'):
                print_board(board)
                print("AI wins! Better luck next time.")
                win_cells = find_win_line(board, ai_r, ai_c, 'X')
                if win_cells:
                    print("Drawing win highlight...", flush=True)
                    draw_win_rect(ser, z_down, win_cells)
                return
            if is_full(board):
                print_board(board)
                print("It's a draw!")
                return

            print_board(board)

    finally:
        try:
            pen_up(ser)           # ensure pen is lifted first
            fast_move(ser, 0, 0)
            grbl_wait_idle(ser)
        except Exception:
            pass
        ser.close()
        print("Arm disconnected.")


if __name__ == "__main__":
    main()
