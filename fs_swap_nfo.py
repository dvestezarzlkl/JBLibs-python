#!/usr/bin/env python3
import os
import pwd
import json
from typing import TypedDict
from .jbjh import JBJH
from .format import bytesTx
from .table import TableField, render_table_rows
from .term import en_color, text_color
import argparse


class SwapProcess(TypedDict):
    swap: int
    pid: int
    user: str
    rss: int
    vsz: int
    comm: str
    cmd: str


def get_swap(pid:str)->int:
    """Získá velikost VmSwap procesu
    Parameters:
        pid (str): PID procesu
    Returns:
        int: velikost VmSwap v kB
    """
    try:
        with open(f'/proc/{pid}/status') as f:
            for line in f:
                if line.startswith('VmSwap:'):
                    return int(line.split()[1])
    except Exception:
        return 0
    return 0

def get_user(pid:str)->str:
    """Získá uživatele procesu
    Parameters:
        pid (str): PID procesu
    Returns:
        str: uživatel procesu
    """
    try:
        stat = os.stat(f'/proc/{pid}')
        return pwd.getpwuid(stat.st_uid).pw_name
    except Exception:
        return '?'

def get_cmdline(pid:str)->str:
    """Získá příkazovou řádku procesu
    Parameters:
        pid (str): PID procesu
    Returns:
        str: příkazová řádka
    """    
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as f:
            raw = f.read().replace(b'\x00', b' ').decode().strip()
            return raw if raw else '?'
    except Exception:
        return '?'

def get_comm(pid:str)->str:
    """Získá název příkazu procesu
    Parameters:
        pid (str): PID procesu
    Returns:
        str: název příkazu
    """
    try:
        with open(f'/proc/{pid}/comm') as f:
            return f.read().strip()
    except Exception:
        return '?'

def get_meminfo(pid:str)->tuple[int,int]:
    """Získá informace o paměti procesu
    Parameters:
        pid (str): PID procesu
    Returns:
        tuple[int,int]: (RSS v kB, VSZ v kB)
    """
    try:
        with open(f'/proc/{pid}/stat') as f:
            parts = f.read().split()
            rss = int(parts[23]) * os.sysconf('SC_PAGE_SIZE') // 1024
            vsz = int(parts[22]) // 1024
            return rss, vsz
    except Exception:
        return 0, 0

def collect_processes(minswap:int=0)->list[SwapProcess]:
    """Shromáždí informace o procesech využívajících SWAP
    Parameters:
        minswap (int): Minimální velikost VmSwap v kB
    Returns:
        list[SwapProcess]: Seznam procesů s informacemi o SWAP a paměti
    """
    if (minswap:=JBJH.is_int(minswap)) is None:
        minswap=0
    procs: list[SwapProcess] = []
    for pid in os.listdir('/proc'):
        if pid.isdigit():
            swap = get_swap(pid)
            if swap >= minswap:
                user = get_user(pid)
                cmd = get_cmdline(pid)
                comm = get_comm(pid)
                rss, vsz = get_meminfo(pid)
                procs.append({
                    'swap': swap,
                    'pid': int(pid),
                    'user': user,
                    'rss': rss,
                    'vsz': vsz,
                    'comm': comm,
                    'cmd': cmd
                })
    return sorted(procs, key=lambda x: x['swap'], reverse=True)

def print_table(
    procs: list[SwapProcess] | None = None, limit: int = 20, cmd_limit: int = 80, legenda: bool = True,
) -> None:
    """Print swap statistics with the command column capped at the requested width."""
    if (limit:=JBJH.is_int(limit)) is None:
        limit=20
    if (cmd_limit:=JBJH.is_int(cmd_limit)) is None or cmd_limit < 1:
        cmd_limit=80
    if procs is None:
        procs = collect_processes()
    fields = {
        "swap": TableField("SWAP", align="right"),
        "pid": TableField("PID", align="right"),
        "user": TableField("USER"),
        "rss": TableField("RSS", align="right"),
        "vsz": TableField("VSZ", align="right"),
        "comm": TableField("COMM"),
        "cmd": TableField("CMD", max_width=cmd_limit),
    }
    data = (
        (bytesTx(proc["swap"] * 1024), proc["pid"], proc["user"],
         bytesTx(proc["rss"] * 1024), bytesTx(proc["vsz"] * 1024), proc["comm"], proc["cmd"])
        for proc in procs[:limit]
    )
    rendered = render_table_rows(data, fields, separator=" ")
    heading, *rows = rendered.rows
    print(heading)
    for index, row in enumerate(rows):
        if index == 0:
            print(text_color(row, en_color.BRIGHT_RED))
        elif index < 5:
            print(text_color(row, en_color.BRIGHT_YELLOW))
        else:
            print(row)

    lgHlp=[
        "\nLegenda barev:",
        f"  {text_color('Červená', en_color.BRIGHT_RED)} - Nejvíce SWAP",
        f"  {text_color('Žlutá', en_color.BRIGHT_YELLOW)} - Mezi 2. a 5. nejvíce SWAP",
        "  Normální - Ostatní procesy",
        # sloupce
        "\nSloupce výstupu:",
        "  SWAP   - objem dat ve swapu (automaticky k/M/G)",
        "  PID    - ID procesu",
        "  USER   - vlastník procesu",
        "  RSS    - Resident Set Size = reálně obsazená RAM (k/M/G)",
        "  VSZ    - Virtual Memory Size = virtuální velikost procesu (k/M/G) (rezervovaná paměť)",
        "  COMM   - název binárky nebo příkazového interpreta",
        "  CMD    - úplný spuštěný příkaz (zkrácený, pokud je dlouhý)",
    ]
    if legenda:
        print("\n".join(lgHlp))

def print_json(procs: list[SwapProcess] | None = None, limit: int = 20) -> None:
    """Vytiskne informace o procesech využívajících SWAP ve formátu JSON
    Parameters:
        procs (list[SwapProcess]|None): seznam procesů, pokud None, shromáždí aktuální
        limit (int): maximální počet procesů k zobrazení
    """
    if (limit:=JBJH.is_int(limit)) is None:
        limit=20
    if procs is None:
        procs = collect_processes()
    print(json.dumps(procs[:limit], indent=2))
