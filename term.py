import enum
from shutil import get_terminal_size  # Shared terminal dimensions, including redirected TTY fallback.
import os
import sys
if os.name == 'nt':
    from .term_windows import WindowsConsole
    _windows_console = WindowsConsole()
else:
    import termios
    _windows_console = None
import time
from typing import Union
from .helper import sleep_ms  # Public compatibility re-export.
import re

_old_settings = None

ANSI_ESCAPE_RE: re.Pattern = re.compile(
    r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])'
)

class TerminalKey(str, enum.Enum):
    """Canonical sequence constants for menu bindings outside key decoding."""

    PAGE_UP = "\x1b[5~"
    PAGE_DOWN = "\x1b[6~"
    HOME = "\x1b[H"
    END = "\x1b[F"
    F3 = "\x1bOR"
    F3_ALT = "\x1b[13~"


def savePos() -> None:
    """Uloží aktuální pozici kurzoru na obrazovce
    
    Returns:
        None
    """
    sys.stdout.write("\033[s") # ANSI sekvence pro uložení pozice kurzoru
    sys.stdout.flush()

def restorePos() -> None:
    """Obnoví pozici kurzoru na obrazovce
    
    Returns:
        None
    """
    sys.stdout.write("\033[u") # ANSI sekvence pro obnovení pozice kurzoru
    sys.stdout.flush()

def clearScreen() -> None:
    """Vymaže obsah obrazovky ale nechá kurzor kde byl
    
    Returns:
        None
    """
    sys.stdout.write("\033[2J") # ANSI sekvence pro vymazání obrazovky
    sys.stdout.flush()

def restoreAndClearDown(returnRestoredPos:bool=False) -> None:
    """Obnoví pozici kurzoru a vymaže obsah obrazovky od pozice kurzoru dolů
    
    Parameters:
        returnRestoredPos (bool, optional): (False) pokud True obnoví pozici kurzoru
    
    Returns:
        None
    """
    sys.stdout.write("\033[u")
    sys.stdout.write("\033[J") # ANSI sekvence pro vymazání od kurzoru dolů
    if returnRestoredPos:
        sys.stdout.write("\033[u") # ANSI sekvence pro obnovení pozice kurzoru
    sys.stdout.flush()

def clearRow(row:int=0, restore:bool=True) -> None:
    """Vymaže řádek na obrazovce

    Parameters:
        row (int, optional): (0) číslo řádku
        restore (bool, optional): (True) obnoví pozici kurzoru
    
    Returns:
        None
    """
    if restore:
        restorePos()
    for _ in range(row):
        sys.stdout.write("\033[2K")  # Vymaže celý řádek
        sys.stdout.write("\033[B")   # Posune kurzor o jeden řádek dolů
    restorePos()

def set_nonBlocking_terminal_input(override:bool=False, exception:bool=False)->None:
    """ Inicializuje neblokující vstup z klávesnice a uloží si původní nastavení terminálu,
    které je možné obnovit pomocí metody reset_terminal()
    
    Parameters:
        override (bool, optional): (False) pokud True, přepíše původní nastavení terminálu
        exception (bool, optional): (False) pokud True, vyvolá výjimku pokud je terminál již inicializován
    """
    global _old_settings
    if _windows_console is not None:
        _windows_console.enable_output()
        return
    if not override:
        if _old_settings:
            if exception:
                raise Exception("Terminal is already initialized")
            return
    _old_settings = termios.tcgetattr(sys.stdin)
    new_settings = termios.tcgetattr(sys.stdin)
    new_settings[3] = new_settings[3] & ~(termios.ECHO | termios.ICANON)
    new_settings[6][termios.VMIN] = 0
    new_settings[6][termios.VTIME] = 0
    termios.tcsetattr(sys.stdin, termios.TCSADRAIN, new_settings)

def reset_and_restore_terminal()->None:
    """Obnoví původní nastavení terminálu
    
    Returns:
        None
    """
    global _old_settings
    if _windows_console is not None:
        return  # getwch does not change the input console mode.
    try:
        if _old_settings:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, _old_settings)
    except Exception as e:
        pass
    finally:
        _old_settings = None

def getK(timeout: float = None) -> Union[str, None]:
    """Čte znak z klávesnice, pokud je k dispozici, jinak vrací None

    Parameters:
        timeout (float, optional): (None) timeout pro čtení klávesnice, pokud je None, čte se nekonečně

    Returns:
        Union[str, False, None]:
            - str: přečtený znak
            - False: pokud timeout
            - None: pokud chyba
    """
    if _windows_console is not None:
        return _windows_console.read(timeout)
    # Read a byte already queued by the TTY immediately. Only sleep when
    # there is no data, and measure the timeout using a monotonic clock.
    deadline = time.monotonic() + timeout if timeout else None
    while True:
        r = os.read(sys.stdin.fileno(), 1)
        if r:
            return r.decode("utf-8", errors="ignore")
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.01, remaining))
        else:
            time.sleep(0.01)


_ESCAPE_SEQUENCE_TIMEOUT = 0.35
_ESCAPE_SEQUENCE_MAX_BYTES = 64


def _read_escape_sequence() -> str:
    """Read exactly one terminal key after ESC, without consuming the next key.

    CSI and SS3 end at their ANSI final byte, not at an idle timeout.
    An incomplete sequence is never returned as a standalone ESC.
    """
    sequence = "\x1b"
    restarted = False
    for _ in range(_ESCAPE_SEQUENCE_MAX_BYTES):
        part = getK(_ESCAPE_SEQUENCE_TIMEOUT)
        if not part:
            # After a malformed prefix followed by another ESC, fail safe:
            # do not accidentally turn a truncated special key into Back.
            return "\x1b\x1b" if restarted and sequence == "\x1b" else sequence
        if part == "\x1b":
            # Resynchronize on a new sequence rather than consuming its tail
            # as part of the malformed previous one.
            sequence = part
            restarted = True
            continue
        sequence += part
        if len(sequence) == 2:
            if part in ("[", "O"):
                continue
            # Alt/Meta or another unsupported ESC combination.
            return sequence
        if "\x40" <= part <= "\x7e":
            if len(sequence) == 3 and sequence[1] == "O" and part in "ABCD":
                # Application cursor mode uses SS3; keep the public arrow
                # key contract identical to normal CSI cursor mode.
                return "\x1b[" + part
            return sequence
        if not "\x20" <= part <= "\x3f":
            return sequence
    return "\x1b\x1b" if sequence == "\x1b" else sequence


def getKey(
    forKeys: str = '',
    q_isExit: bool = False,
    ENTER_isExit: bool = False,
    ESC_isExit: bool = False,
    timeout: float | None = None,
) -> str | bool | None:
    """
    Čeká na stisk klávesy a tu vrací do volající funkce, podporuje esc sekvence šipek
    
    ESC sekvence šipek    
        - `\\x1b[A` - Šipka nahoru
        - `\\x1b[B` - Šipka dolů
        - `\\x1b[C` - Šipka doprava
        - `\\x1b[D` - Šipka doleva
    
    Parameters:    
        forKeys (str, optional): ('') jeden znak nebo více znaků,  pokud:
            - je zadáno, tak návrat jen když je stisknutý znak obsažený ve forKeys
            - je prázdný řetězec, tak návrat na jakýkoliv stisk klávesy a tento je vrácen
        q_isExit (bool,optional): (False) pokud je True, tak stisk klávesy 'q' ukončí tuto funkci a vrátí False
        ENTER_isExit (bool,optional): (False) pokud je True, tak stisk klávesy ENTER ukončí tuto funkci a vrátí True
        ESC_isExit (bool): (False) pokud je True, tak stisk klávesy ESC ukončí tuto funkci a vrátí False
        timeout: Volitelný kladný počet sekund. Po vypršení vrátí None, nikoli ESC/False.

    Returns:
        Union[str,bool,None]
            1. když str  
                - znak klávesy  
                - Escape sekvence šipek
            2. když bool
                - True když zaplý ENTER a je stisklý
                - False když je zaplý ESC a je stisklý
            3. None při chybě - např break

    """
    forKeys = str(forKeys).lower()
    if timeout is not None and timeout <= 0:
        raise ValueError("timeout must be positive or None")
    deadline = None if timeout is None else time.monotonic() + timeout

    set_nonBlocking_terminal_input()
    try:
        while True:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return None
            key = getK(remaining) if deadline is not None else getK()
            if not key:
                continue
            if key == "\x1b":
                key = _read_escape_sequence()
                if key == "\x1b":
                    if ESC_isExit:
                        return False
                    continue
                # A filtered yes/no prompt must not accept arrows, Alt
                # combinations or fragments as an ordinary answer.
                if forKeys:
                    continue
                return key

            if key in ("\n", "\r") and ENTER_isExit:
                return True
            normalized = key.strip().lower()
            if normalized == "q" and q_isExit:
                return False
            if forKeys:
                if normalized and normalized in forKeys:
                    return normalized
            else:
                return key
    finally:
        reset_and_restore_terminal()


def reset()->None:
    """ Provede reset terminálu, pokud je to možné
    
    Returns:
        None
    """
    if _windows_console is not None:
        return
    try:
        fd = sys.stdin.fileno()
        if fd is not None:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, termios.tcgetattr(fd))
            except termios.error:
                pass  # Může nastat, pokud terminál není v nestandardním režimu
    except Exception as e:
        pass
    try:
        os.system('stty sane')  # Tento příkaz funguje pouze na systémech UNIX
    except Exception as e:
        pass
def text_remove_terminal_ASCII_ESC(text:str)->str:
    """ Vrátí text bez ASCII ESC sekvencí
    
    Parameters:
        text (str): text pro odstranění ASCII ESC sekvencí
        
    Returns:
        str: text bez terminálových ASCII ESC sekvencí
    """
    return ANSI_ESCAPE_RE.sub('', text)

def text_inverse(text:str)->str:
    """ Vrátí text s inverzním zobrazením
    
    Parameters:
        text (str): text pro inverzní zobrazení
        
    Returns:
        str: text s inverzním zobrazením
    """
    return f"\033[7m{text}\033[0m"

def cls(_flush:bool=True)->None:
    """ Vymaže obsah obrazovky pomocí ASCII  
    a resetuje kurzor na začátek obrazovky
    
    Returns:
        None
    """
    if _windows_console is not None:
        _windows_console.enable_output()
    print("\033[2J\033[H", end="",flush=_flush)
    # \033[2J - Vymaže obrazovku
    # \033[H - Posune kurzor na začátek obrazovky

class en_color(enum.Enum):
    """ Barvy pro text v terminálu pomocí ANSI kódů """
    
    RESET = "\033[0m"
    BLACK = "\033[30m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    BOLD = "\033[1m"
    UNDERLINE = "\033[4m"
    REVERSED = "\033[7m"
    # jasnější barvy
    BRIGHT_BLACK = "\033[90m"
    BRIGHT_RED = "\033[91m"
    BRIGHT_GREEN = "\033[92m"
    BRIGHT_YELLOW = "\033[93m"
    BRIGHT_BLUE = "\033[94m"
    BRIGHT_MAGENTA = "\033[95m"
    BRIGHT_CYAN = "\033[96m"
    BRIGHT_WHITE = "\033[97m"
    
def text_color(text:str, color:en_color, removeInnerColors:bool=False, inverse:bool=False, bold:bool=False)->str:
    """ Vrátí text obalený ANSI kódy pro zvolenou barvu
    pokud text nějakou barvu již obsahuje a removeInnerColors je True,
    tak tyto barvy odstraní před obalením novou barvou.
    Parameters:
        text (str): text pro obalení barvou
        color (en_color): barva pro obalení textu
        removeInnerColors (bool, optional): (False) pokud True, odstraní vnitřní barvy z textu
        inverse (bool, optional): (False) pokud True, použije inverzní barvu
        bold (bool, optional): (False) pokud True, použije tučný text
    Returns:
        str: text obalený zvolenou barvou
    """
    if removeInnerColors:
        text = re.sub(r'\x1b\[[0-9;]*m', '', text)

    prefix = ""
    suffix = ""

    if bold:
        prefix += "\033[1m"
        suffix = "\033[22m" + suffix   # vypne jen bold

    if inverse:
        prefix += "\033[7m"
        suffix = "\033[27m" + suffix   # vypne jen inverse

    if color:
        prefix += color.value
        suffix = "\033[39m" + suffix   # reset jen foreground barvy

    return f"{prefix}{text}{suffix}"


def format_processing_message(template:str, value:object="") -> str:
    """Format an immediate post-selection processing message.

    Canonical placeholder is ``{value}``; ``%v%`` is kept as a compact alias
    for terminal callers. ANSI sequences are stripped from the selected value.
    A malformed custom format string must never break the action itself.
    """
    if not isinstance(template, str) or not template:
        return ""
    clean_value = text_remove_terminal_ASCII_ESC(str(value)).strip()
    text = template.replace("%v%", clean_value)
    try:
        return text.format(value=clean_value)
    except (KeyError, IndexError, ValueError):
        return text


def print_processing_status(template:str|None, value:object="", color:en_color=en_color.BRIGHT_CYAN) -> None:
    """Print and flush immediate feedback after a valid user choice.

    ``None`` or an empty string disables the feedback. This helper is intended
    for non-secret choice labels/values, never passwords or credentials.
    """
    if not template:
        return
    text = format_processing_message(template, value)
    if text:
        print(text_color(text, color=color), flush=True)
