#!/usr/bin/env python3

# Version History
# ===============
# 2026-12-06
# - Refactor to support calling from webpage
# - Fix CPU name duplication if leaderboard needs to be filled
# - Add explicit `byteorder="big"` for 3.9.6 compatibility for MiSTer
# - Lint/whitespace fixes
#
# 2026-11-15
# - Randomize name list if more than 31 entries exist in input json
#
# 2026-09-26
# - Initial release

import argparse
import io
import json
import random
import sys
from collections import Counter
from typing import Optional

OFFSETS = {
    "PLAYERNAMES":       int("0x001838f2", 16),
    "PLAYER2OFFSET1":    int("0x001838f0", 16),
    "PLAYER2OFFSET2":    int("0x00183aa0", 16),
    "TITLESCREEN":       int("0x0017f922", 16),
    "COURSEPOINTERS":    int("0x00183352", 16) + 4, # move to second pointer
    "NAMEPOINTER_START": int("0x00183362", 16), # first name pointer; should start 16 bytes after COURSEPOINTERS
    "NAMESTRINGS_START": int("0x00183552", 16),  # first string start; should start 496 bytes after NAMEPOINTER_START
}

NAMEPOINTER_START = b"\x00\x08\x33\x62"
NAMESTRINGS_START = b"\x00\x08\x35\x52"

DEFAULT_NAMES = [
    # USA
    "PERSHING", "SIMPSON", "COLT", "GAMOW", "TANGUY",
    "MACNAMARA", "BURBANK", "HANKINS", "CARNEGIE", "MENDENHALL",
    "KUSCH", "SINCLAIR", "GIDDINGS", "AGASSIZ", "WEAVER",
    "JEFFERSON", "DANILOVA", "SAROYAN", "LANGLEY", "COMPTON",
    "RUTH", "ARNOLD", "VAN LOON", "FLANAGAN", "NIMITZ",
    "DAVIS", "CHANDLER", "WILLIAMS", "MACLURE", "KIRK",
    "OGBURN",
    # GER
    "TYNDALL", "OWEN", "GIRTIN", "CARLYLE", "HARVEY",
    "DOYLE", "BYRON", "PUSEY", "JENNER", "ALBERTZ",
    "WEBERN", "KIRCHHOFF", "STEINTHAL", "TIRPITZ", "DOPPLER",
    "HEIDEGGER", "ESPINEL", "SARMIENTO", "LOS RIOS", "BAROJA",
    "BALBOA", "ANTOINE", "VINCENT", "CALNOT", "SAND",
    "DEBUSSY", "VALIGNIANI", "GADOLIN", "KIVI", "SENGHOR",
    "DE SITTER",
    #AUS
    "HILLARY", "SANDERSON", "HYNDMAN", "FOWLER", "POWELL",
    "WEBB", "BAXTER", "STEPHENSON", "SMIRKE", "HARDINGE",
    "ELIOT", "KEAN", "THORPE", "DARWIN", "PIRKIN",
    "WELLS", "SENIOR", "BALFOUR", "KNOTT", "NORTH",
    "CAMPBELL", "THATCHER", "CHAMBERLAIN", "BEARDSLEY", "KAYBANDA",
    "NYERERE", "HASSAN", "BANDA", "SABRI", "GHARI",
    "KIMBANGU",
    # JAP
    "YAMAMOTO", "DATE", "YUKAWA", "HASHIMOTO", "ONO",
    "FUJIMORI", "KAIEDA", "TAKEDA", "MIFUNE", "KUROSAWA",
    "SAKAMOTO", "SHIMADA", "TEZUKA", "LEE", "AN",
    "WEI", "YANG", "HUA", "HAN", "CHOU",
    "KIM", "PAK", "NGUYEN", "NEHRU", "MURAD",
    "PANDIT", "KAWAKIBI", "QUWWATLI", "SAUUMA", "ERMAK",
    "YESUGAI"
]


def prepString(data: str, len: int, center: bool = False) -> bytes:
    """Prep string for writing
    - leading/trailing white spaces
    - truncate to len
    - center string in buffer with spaces
    - byteswap
    """
    data = data.strip()[:len]
    if center:
        data = data.center(len)
    else:
        data = data.ljust(len)
    return byteswap(data.encode())


def prepLeaderboardNames(names: list[str]) -> list[str]:
    cleanNames = []
    for name in names:
        cleanNames.append(name.strip()[:12])
    return cleanNames


def buildLeaderboardByteSwapped(names: list[str]) -> bytes:
    # Join as a single Byte string
    namesBytes = b"\xfe".join(name.encode() for name in names)
    # add terminator for final name in the list
    namesBytes += b"\xfe"
    # add an extra byte so byteswap succeeds
    if 1 == len(namesBytes) % 2:
        namesBytes += b"\xfe"
    return byteswap(namesBytes)


def buildLeaderboardPtrs(names: list[str]) -> list[int]:
    # for N > 1, offset of element N == offset of N-1 + len(N-1) + 1
    # offset of element 0 == NAMESTRINGS_START
    namePtrs = [int.from_bytes(NAMESTRINGS_START, byteorder="big")]
    for n, _ in enumerate(names, start=1):
        namePtrs.append(len(names[n - 1]) + namePtrs[n - 1] + 1)
    # 32nd doesn't matter because all leaderboards are using the same pointer
    return namePtrs[0:31]


def encodePlayerNames(p1: str, p2: str) -> bytes:
    """Returns byteswapped names with '\xfe' ready for writing"""
    return byteswap(
        p1.strip()[:12].ljust(12).encode()
        + b"\xfe"
        + p2.strip()[:12].ljust(12).encode()
        + b"\xfe"
    )


def byteswap(data: bytes, word_size: int = 2) -> bytes:
    """
    Reverse the byte order within each word. ChatGPT shat this one out.
    """
    if word_size <= 0:
        raise ValueError("word_size must be positive")
    if len(data) % word_size:
        raise ValueError("data length must be a multiple of word_size")
    return b"".join(
        data[i : i + word_size][::-1] for i in range(0, len(data), word_size)
    )


def writeIpsPatch(filename: str, data: dict) -> None:
    with open(filename, "w+b") as file:
        write_ips_to_stream(file, data)


def build_inputs_from_fields(
    title_raw: str = "",
    p1_raw: str = "",
    p2_raw: str = "",
    cpu_raw_lines: Optional[list[str]] = None,
) -> tuple[dict, list[str]]:
    logs: list[str] = []
    inputs: dict = {
        "player1": "PLAYER 1",
        "player2": "PLAYER 2",
    }

    trimmed_title = (title_raw or "").strip()
    if len(trimmed_title) > 0:
        inputs["title"] = trimmed_title
        logs.append(f"++ Setting title copyright to [{inputs['title']}]")
    else:
        logs.append("-- Skipping title screen change")

    p1_clean = (p1_raw or "").strip()
    if len(p1_clean) > 0:
        inputs["player1"] = p1_clean
        logs.append(f"++ Setting P1 name to [{inputs['player1']}]")
    else:
        logs.append("-- Default P1 name to [PLAYER 1]")

    p2_clean = (p2_raw or "").strip()
    if len(p2_clean) > 0:
        inputs["player2"] = p2_clean
        logs.append(f"++ Setting P2 name to [{inputs['player2']}]")
    else:
        logs.append("-- Default P2 name to [PLAYER 2]")

    raw_cpu = [line.strip() for line in (cpu_raw_lines or []) if line.strip()]
    if len(raw_cpu) > 0:
        inputs["cpu"] = list(dict.fromkeys(raw_cpu))
        dupes = {name for name, count in Counter(raw_cpu).items() if count > 1}
        length = len(inputs["cpu"])
        logs.append(f"++ Found [{length}] unique CPU names")
        if len(dupes) > 0:
            logs.append(f"  -- Duplicates found: [{dupes}]")
        if length < 31:
            needed = 31 - length
            existing_set = set(inputs["cpu"])
            available_defaults = [n for n in DEFAULT_NAMES if n not in existing_set]
            if len(available_defaults) >= needed:
                filler = random.sample(available_defaults, needed)
            else:
                filler = available_defaults + random.sample(
                    DEFAULT_NAMES, needed - len(available_defaults)
                )
            logs.append(f"  ++ Adding [{needed}] names from default list")
            inputs["cpu"].extend(filler)
        elif 31 < length:
            logs.append(
                f"  ++ Randomly selecting 31 names from [{length}] available names"
            )
            inputs["cpu"] = random.sample(inputs["cpu"], 31)
    else:
        logs.append("-- Skipping CPU leaderboard names")

    return inputs, logs


def write_ips_to_stream(out, data: dict) -> None:
    # PATCH header
    out.write(b"PATCH")

    if "title" in data:
        # title screen
        out.write(OFFSETS["TITLESCREEN"].to_bytes(3, byteorder="big"))
        out.write(b"\x00\x18")  # 24
        out.write(prepString(data["title"], 24, True))

    if "cpu" in data:
        # course name pointers
        out.write(OFFSETS["COURSEPOINTERS"].to_bytes(3, byteorder="big"))
        out.write(b"\x00\x0c")  # 12
        # points all courses to USA's name pointer "$83362", i.e., (08 00 62 33)
        out.write(byteswap(NAMEPOINTER_START))
        out.write(byteswap(NAMEPOINTER_START))
        out.write(byteswap(NAMEPOINTER_START))

        cleanNames = prepLeaderboardNames(data["cpu"])
        namePtrs = buildLeaderboardPtrs(cleanNames)

        # write leaderboard pointers
        out.write(OFFSETS["NAMEPOINTER_START"].to_bytes(3, byteorder="big"))
        out.write(b"\x00\x7c")  # 124
        for ptr in namePtrs:
            out.write(byteswap(int(ptr).to_bytes(4, byteorder="big")))

        byteSwappedNames = buildLeaderboardByteSwapped(cleanNames)
        # write leaderboard names
        out.write(OFFSETS["NAMESTRINGS_START"].to_bytes(3, byteorder="big"))
        out.write(len(byteSwappedNames).to_bytes(2, byteorder="big"))
        out.write(byteSwappedNames)

    # always update player names
    # update player2 name start offset assuming P1 is 12 bytes long
    # lazy, but it's fine
    out.write(OFFSETS["PLAYER2OFFSET1"].to_bytes(3, byteorder="big"))
    out.write(b"\x00\x01")  # 1
    out.write(b"\xff")

    out.write(OFFSETS["PLAYER2OFFSET2"].to_bytes(3, byteorder="big"))
    out.write(b"\x00\x01")  # 1
    out.write(b"\xff")

    # write player names
    out.write(OFFSETS["PLAYERNAMES"].to_bytes(3, byteorder="big"))
    out.write(b"\x00\x1a")  # 26
    out.write(encodePlayerNames(data["player1"], data["player2"]))

    # EOF footer
    out.write(b"EOF")


def generate_ips_bytes(
    title_raw: str = "",
    p1_raw: str = "",
    p2_raw: str = "",
    cpu_raw_lines: Optional[list[str]] = None,
) -> tuple[list[int], list[str]]:
    inputs, logs = build_inputs_from_fields(title_raw, p1_raw, p2_raw, cpu_raw_lines)
    buf = io.BytesIO()
    write_ips_to_stream(buf, inputs)
    return list(buf.getvalue()), logs


def readInput(filename: str) -> tuple[dict, list[str]]:
    with open(filename, "r", encoding="utf-8") as file:
        data = json.load(file)

    title_raw = data.get("title") if isinstance(data.get("title"), str) else ""
    p1_raw = data.get("player1") if isinstance(data.get("player1"), str) else ""
    p2_raw = data.get("player2") if isinstance(data.get("player2"), str) else ""
    cpu_raw = (
        [str(item) for item in data["cpu"]]
        if isinstance(data.get("cpu"), list)
        else None
    )

    return build_inputs_from_fields(title_raw, p1_raw, p2_raw, cpu_raw)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="ntm-name-patcher.py",
        usage="python3 %(prog)s <infile> [-o|--output outfile]",
        description="""Generate an IPS patch 200-p1.p1 that allows custom CPU leaderboard names, player names, and title screen.""",
        add_help=True,
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
The input json file should take the following format:
{
    "title": "Title",
    "player1": "P1",
    "player2": "P2",
    "cpu": [
            "john",
            "jacob",
            "mary",
            ...
        ]
}

Notes:
- All strings will be stripped of leading/trailing spaces.
- CPU and Player names will be truncated to 12 characters.
- Title string will be truncated to 24 characters and centered.
- If CPU names exist, all courses will use the same set of names.
- Only the first 31 CPU names will be used.
- If there are less than 31 CPU names, default names will fill the remainder.
""",
    )

    parser.add_argument(
        "infile", type=str, help="Input .json file; see format/example below"
    )
    parser.add_argument(
        "-o",
        "--outfile",
        type=str,
        default="200-p1.p1.ips",
        help="Name of the IPS patch file\nDefault: '200-p1.p1.ips'",
    )

    if len(sys.argv) < 2:
        parser.print_help(sys.stderr)
        sys.exit(1)

    args = parser.parse_args()

    data, logs = readInput(args.infile)
    for line in logs:
        print(line)

    writeIpsPatch(args.outfile, data)
    print(f"++ Wrote IPS patch to [{args.outfile}]")


if __name__ == "__main__":
    main()
