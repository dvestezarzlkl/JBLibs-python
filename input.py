from __future__ import annotations

from dataclasses import dataclass

import bcrypt,os
from .lng.default import * 
from .helper import loadLng
from .term import TerminalKey, restoreAndClearDown,savePos,getKey,cls,reset,text_color,en_color,print_processing_status,text_remove_terminal_ASCII_ESC
loadLng()

import re, getpass, importlib
from ipaddress import ip_network
from .c_menu import FilterScope, MenuFilter, printBlock,onSelReturn,c_menu_block_items,c_menu_item
from typing import Union,Callable,Optional,Any
from .format import cliSize
from pathlib import Path
from .fs_helper import fs_menu,e_fs_menu_select,c_fs_itm
from .jbjh import JBJH

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .c_menu import c_menu_block_items
    
__VERSION__ = "3.8.0"
    
confirm_choices: list[tuple[str, str]] = [
    ['y', TXT_INPUT_YES],
    ['n', TXT_INPUT_NO],
]

_minMessageWidth:int=0

_terminal_histories: dict[str, list[str]] = {}
_terminal_history_loaded: set[str] = set()

def _get_terminal_readline():
    """Return an available readline-compatible module, if any."""
    for module_name in ("readline", "pyreadline", "pyreadline3"):
        try:
            return importlib.import_module(module_name)
        except ImportError:
            continue
    return None

def _readline_history(readline) -> list[str]:
    if readline is None or not all(
        hasattr(readline, attr)
        for attr in ("get_current_history_length", "get_history_item")
    ):
        return []
    return [
        value
        for index in range(1, readline.get_current_history_length() + 1)
        if (value := readline.get_history_item(index)) is not None
    ]

def _set_readline_history(readline, values: list[str]) -> None:
    if readline is None or not hasattr(readline, "clear_history"):
        return
    readline.clear_history()
    if hasattr(readline, "add_history"):
        for value in values:
            readline.add_history(value)

def _load_terminal_history(history_key: str, history_file: str | None, history_length: int) -> list[str]:
    if history_key in _terminal_history_loaded:
        return list(_terminal_histories.get(history_key, []))
    values: list[str] = []
    if history_file:
        try:
            values = Path(history_file).expanduser().read_text(encoding="utf-8").splitlines()
        except (FileNotFoundError, OSError, UnicodeError):
            values = []
    if history_length > 0:
        values = values[-history_length:]
    _terminal_histories[history_key] = values
    _terminal_history_loaded.add(history_key)
    return list(values)

def _save_terminal_history(history_key: str, values: list[str], history_file: str | None, history_length: int) -> None:
    if history_length > 0:
        values = values[-history_length:]
    _terminal_histories[history_key] = list(values)
    _terminal_history_loaded.add(history_key)
    if not history_file:
        return
    path = Path(history_file).expanduser()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join(values)
        path.write_text(text + ("\n" if text else ""), encoding="utf-8")
    except OSError:
        pass

class terminal_command:
    """Declarative terminal dispatcher item."""

    def __init__(
        self,
        fn: Callable[["terminal_context", str], object],
        help: Union[str, list[str], Callable[["terminal_context"], str | list[str] | None], None] = None,
        hidden: bool = False,
    ):
        if not callable(fn):
            raise ValueError("Parameter fn must be callable")
        if not isinstance(hidden, bool):
            raise ValueError("Parameter hidden must be bool")
        self.fn = fn
        self.help = help
        self.hidden = hidden


class terminal_context:
    """Runtime context passed to terminal renderers and command handlers."""

    def __init__(self, owner: Any = None):
        self.owner: Any = owner
        self.lastInput: str = ""
        self.command: str = ""
        self.args: str = ""
        self.result: Any = None
        self.history: list[str] = []
        self.commands: dict[str, terminal_command] = {}
        self.fnPrefix: str = ":"

    def help(self) -> "c_menu_block_items":
        """Build dynamic help rows from the active command dispatcher."""
        items = c_menu_block_items()
        for name, command in self.commands.items():
            if command.hidden or command.help is None:
                continue
            value = command.help(self) if callable(command.help) else command.help
            if value is None:
                continue
            rows = [value] if isinstance(value, str) else value
            if not isinstance(rows, list) or not all(isinstance(row, str) for row in rows):
                raise ValueError(f"Help for command '{name}' must be str, list[str] or None")
            for row in rows:
                row = row.strip()
                if row:
                    items.append(f"{self.fnPrefix}{name} {row}")
                else:
                    items.append(f"{self.fnPrefix}{name}")
        return items


def terminal(
    header: Union[str, "c_menu_block_items", list, Callable[[terminal_context], object], None] = None,
    title: Union[str, "c_menu_item", None] = None,
    footer: Union[str, "c_menu_block_items", list, Callable[[terminal_context], object], None] = None,
    defaultExit: str | None = "q",
    prompt: str = f">>> {TXT_INPUT_A}: ",
    fnPrefix: str = ":",
    commands: dict[str, Union[terminal_command, Callable[[terminal_context, str], object]]] | None = None,
    context: Any = None,
    historyKey: str = "default",
    historyFile: str | None = None,
    historyLength: int = 50,
    maxLen: int = 0,
    minMessageWidth: int = 0,
    showExit: bool = True,
    clearScreen: bool = True,
) -> str | None:
    """Interactive command console with isolated readline history.

    header/footer accept str, list, c_menu_block_items or callable(ctx).
    title is intentionally static: str or one c_menu_item (its label is used).
    commands are matched after fnPrefix. Values may be terminal_command or a
    callable(ctx, args); terminal_command adds dynamic help metadata.
    context is exposed as ctx.owner.
    """
    if not isinstance(historyKey, str) or not historyKey:
        raise ValueError("Parameter historyKey must be non-empty string")
    if defaultExit is not None and not isinstance(defaultExit, str):
        raise ValueError("Parameter defaultExit must be string or None")
    if not isinstance(prompt, str):
        raise ValueError("Parameter prompt must be string")
    if not isinstance(fnPrefix, str):
        raise ValueError("Parameter fnPrefix must be string")
    if commands is not None and not isinstance(commands, dict):
        raise ValueError("Parameter commands must be dict or None")
    if title is not None and not isinstance(title, (str, c_menu_item)):
        raise ValueError("Parameter title must be str, c_menu_item or None")
    if (historyLength := JBJH.is_int(historyLength)) is None or historyLength < 0:
        raise ValueError("Parameter historyLength must be non-negative integer")
    if (maxLen := JBJH.is_int(maxLen)) is None or maxLen < 0:
        raise ValueError("Parameter maxLen must be non-negative integer")
    if (minMessageWidth := JBJH.is_int(minMessageWidth)) is None or minMessageWidth < 0:
        raise ValueError("Parameter minMessageWidth must be non-negative integer")
    if not minMessageWidth:
        minMessageWidth = _minMessageWidth

    normalized_commands: dict[str, terminal_command] = {}
    for name, command in (commands or {}).items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Command names must be non-empty strings")
        if isinstance(command, terminal_command):
            normalized_commands[name] = command
        elif callable(command):
            normalized_commands[name] = terminal_command(command)
        else:
            raise ValueError(f"Command '{name}' must be terminal_command or callable")

    ctx = context if isinstance(context, terminal_context) else terminal_context(context)
    ctx.commands = normalized_commands
    ctx.fnPrefix = fnPrefix

    def resolve(value):
        return value(ctx) if callable(value) else value

    def as_items(value) -> "c_menu_block_items":
        value = resolve(value)
        if isinstance(value, c_menu_block_items):
            return value
        items = c_menu_block_items()
        if value is None or value == "":
            return items
        if isinstance(value, list):
            return c_menu_block_items(value)
        items.append(str(value))
        return items

    def title_items() -> "c_menu_block_items":
        items = c_menu_block_items()
        if isinstance(title, c_menu_item):
            items.append(title.label)
        elif title:
            items.append(title)
        return items

    def render(middle=None) -> None:
        if clearScreen:
            cls()
        header_items = as_items(header)
        body_items = title_items()
        if middle is not None:
            for item in as_items(middle):
                body_items.append(item)
        footer_items = as_items(footer)
        if showExit and defaultExit:
            footer_items.append(f"{defaultExit} = {TXT_END}")
        for item in footer_items:
            body_items.append(item)
        if header_items or body_items:
            printBlock(header_items, body_items, eof=True, min_width=minMessageWidth)

    readline = _get_terminal_readline()
    outside_history = _readline_history(readline)
    console_history = _load_terminal_history(historyKey, historyFile, historyLength)
    ctx.history = list(console_history)
    _set_readline_history(readline, console_history)

    try:
        render()
        while True:
            try:
                value = str(input(prompt))
            except EOFError:
                return None

            ctx.lastInput = value
            current_history = _readline_history(readline)
            if readline is None:
                current_history = [*console_history, value] if value else console_history
            console_history = list(current_history)
            ctx.history = list(console_history)

            if defaultExit is not None and value.strip().lower() == defaultExit.lower():
                if console_history and console_history[-1] == value:
                    console_history.pop()
                ctx.history = list(console_history)
                _save_terminal_history(historyKey, console_history, historyFile, historyLength)
                return None

            if maxLen and len(value) > maxLen:
                if console_history and console_history[-1] == value:
                    console_history.pop()
                ctx.history = list(console_history)
                _save_terminal_history(historyKey, console_history, historyFile, historyLength)
                value = value[:maxLen]
                ctx.lastInput = value

            _save_terminal_history(historyKey, console_history, historyFile, historyLength)

            stripped = value.strip()
            if fnPrefix and normalized_commands and stripped.startswith(fnPrefix):
                command_line = stripped[len(fnPrefix):].strip()
                lowered = command_line.lower()
                match = None
                for name in sorted(normalized_commands, key=len, reverse=True):
                    key = name.strip().lower()
                    if lowered == key or lowered.startswith(key + " "):
                        match = name
                        break
                if match is not None:
                    key = match.strip()
                    ctx.command = key
                    ctx.args = command_line[len(key):].strip()
                    ctx.result = normalized_commands[match].fn(ctx, ctx.args)
                    render(ctx.result)
                    continue

            ctx.command = ""
            ctx.args = ""
            ctx.result = None
            return value
    finally:
        _set_readline_history(readline, outside_history)

def validate_port(port: Union[int,str], full:bool=False) -> bool:
    """
    Kontroluje zda je port v rozsahu 10000 až 65000 nebo 1 až 65535 podle parametru full
    
    Pokud na Linuxu není user root tak je povolený rozsah 1024 až 65535, jinak 1 až 65535
    
    Parameters:
        port (Union[int,str]): číslo portu
        full (bool): pokud je True, tak je rozsah 1 až 65535, jinak 1024 až 65535
        
    Returns:
        bool: True pokud je port v rozsahu, jinak False
    """
    try:
        if isinstance(port, str):
            port=port.strip()
            if port == '':
                return False
        port = int(port)
    except ValueError:
        return False    
    if full:
        return 1 <= port <= 65535
    else:
        return 1024 <= port <= 65535

def get_username(
    messagePrefix:None,
    make_cls: bool=False,
    maxLength:int=50,
    minMessageWidth:int=0,
    regExpStr: str = r'^[\w_-]+$'
) -> str:
    """
    Čeká na zadání uživatelského jména, validuje ho a vrací
    povolené znaky jsou alfanumerické znaky a-Z , podtržítko a pomlčka
    
    Parameters:
        assMessagestr (None): text který se zobrazí uživateli jako další řádek pod výzvou, pokud je zadáno
        make_cls (bool): pokud je True, tak se před zadáním smaže obrazovka
        maxLength (int): maximální délka jména, pokud je 0, tak není omezená
        minMessageWidth (int): minimální šířka zprávy
        regExpStr (str): regulární výraz pro validaci uživatelského jména
        
    Returns:
        str: uživatelské jméno
        None: pokud uživatel zadá 'q' pro ukončení
    """
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth
    
    if (maxLength := JBJH.is_int(maxLength)) is None or maxLength <= 0:
        raise ValueError("Parameter maxLength must be positive integer")
    
    tx=text_color(TXT_INPUT_USERNAME, color=en_color.BRIGHT_CYAN)
    tx+= f"\n  {messagePrefix}" if messagePrefix else ""
    
    return get_input(
        tx,
        False,
        re.compile(regExpStr),
        maxLength,
        make_cls,
        TXT_SSMD_ERR17,
        minMessageWidth=minMessageWidth
    )

def get_input(
        action: str,
        accept_empty: bool = False,
        rgx:Union[re.Pattern,Callable,str]=None, # např re.compile(r'\d+')
        maxLen=0,
        clearScreen:bool=False,
        errTx:str=TXT_SSMD_ERR18,
        titleNote:str="",
        minMessageWidth:int=0
    ) -> str|None:
    """
    Obecná funkce pro získání vstupu od uživatele, validuje vstup
    
    Parameters:
        action (str): text který se zobrazí uživateli
        accept_empty (bool) (False): pokud je True, tak je povolen prázdný vstup
        rgx (Union[re.Pattern,Callable,str]) (None): regulární výraz nebo funkce pro validaci vstupu,
            funkce má syntaxi: `def funkce(vstup:str)->bool`        
        maxLen (int) (0): maximální délka vstupu
        clearScreen (bool) (False): pokud je True, tak se před zadáním smaže obrazovka
        errTx (str) ("default text"): text chybové hlášky
        titleNote (str) (""): text poznámky
        minMessageWidth (int) (0): minimální šířka zprávy
    
    Returns:
        Union(str,None): vstup od uživatele
            - str: pokud je zadán vstup a je validní
            - None: pokud je zadáno 'q'
    """
    if not isinstance(action, str):
        raise ValueError("Parameter action must be string")
    if not isinstance(errTx, str):
        raise ValueError("Parameter errTx must be string")
    if not isinstance(titleNote, str):
        raise ValueError("Parameter titleNote must be string")
    if not isinstance(rgx, (re.Pattern, Callable, str)) and rgx is not None:
        raise ValueError("Parameter rgx must be re.Pattern or callable function")
    if isinstance(rgx, str):
        rgx=re.compile(rgx)
    if (clearScreen := JBJH.is_bool(clearScreen)) is None:
        raise ValueError("Parameter clearScreen must be bool")
    if (maxLen := JBJH.is_int(maxLen)) is None or maxLen < 0:
        raise ValueError("Parameter maxLen must be non-negative integer")
    if (minMessageWidth := JBJH.is_int(minMessageWidth)) is None or minMessageWidth < 0:
        raise ValueError("Parameter minMessageWidth must be non-negative integer")
    
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth    
    
    err:str=""
    i=[action]
    s=[f"q = {TXT_END}"]
    if titleNote != "":
        s.append(titleNote)
    if clearScreen:
        cls()
        
    reset()
    print("\033[s", end="") # uložení pozice kurzoru
    try:
        while True:
            print("\033[u", end="")  # ANSI sekvence pro obnovení pozice kurzoru
            print("\033[J", end="")  # Vymaže od kurzoru dolů
            
            printBlock(i, s, eof=True,min_width=minMessageWidth)
            if err:
                print(text_color(err, color=en_color.RED, bold=True,inverse=True))
                print("")
                err=""

            inputText = input(f">>> {TXT_INPUT_A}: ")
            inputText = str(inputText)
            err=""
            if inputText.lower() == 'q':
                return None
            if accept_empty and inputText == "":
                return ""
            
            if maxLen == 0 or len(inputText) <= maxLen:
                if isinstance(rgx, re.Pattern):
                    if re.match(rgx, inputText):
                        return inputText
                elif callable(rgx):
                    if rgx(inputText) is True:
                        return inputText
                else:
                    return inputText
                    
            err = text_color(errTx, color=en_color.BRIGHT_RED)
    finally:
        restoreAndClearDown()

# Helper function to get password
def get_pwd(
    action: str = "",
    make_cls:bool=False,
    minMessageWidth:int=0,
    regExpStr: str = r'^[\w\d!@#$%^&*()-_=+]+$',
    minLen: int = 8,
    maxLen: int = 64,
    errTx: str = TXT_SSMD_ERR19
) -> str:
    r"""
    Ask for a password, validate it, and return the valid password.
    
    Parameters:
        action (str) (""): text which will be displayed to the user
        make_cls (bool) (False): if True, the screen will be cleared before input
        minMessageWidth (int) (0): minimum message width
        regExpStr (str) (r'^[\w\d!@#$%^&*()-_=+]+$'): regular expression for password validation
        minLen (int) (8): minimum length of the password
        maxLen (int) (64): maximum length of the password
        errTx (str) (TXT_SSMD_ERR19): error message text
        
    Returns:
        str: password
        None: if the user inputs 'q' to quit
    """
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth    
    
    if (minLen := JBJH.is_int(minLen)) is None or minLen < 4:
        raise ValueError("Parameter minLen must be non-negative integer >= 4")
    if (maxLen := JBJH.is_int(maxLen)) is None or maxLen < 0:
        raise ValueError("Parameter maxLen must be non-negative integer")
    if minLen > maxLen:
        raise ValueError("Parameter minLen must be less than or equal to maxLen")
    
    errTx = errTx.format(minLen=minLen, maxLen=maxLen)
    
    err=""
    savePos()
    if make_cls:
        cls()
    if not isinstance(action, str):
        action=""
    if action:
        action = f": {action}"
    i=[ text_color(f"{TXT_INPUT_PWD}{action}", color=en_color.BRIGHT_CYAN)]
    s=[f"q = {TXT_END}"]
    
    print("\033[s", end="") # uložení pozice kurzoru
    try:
        while True:
            restoreAndClearDown()
            
            printBlock(i, s, eof=True, min_width=minMessageWidth)
            if err:
                print(err)
                print("")
                err=""

            pwd = getpass.getpass(f">>> {TXT_INPUT_A}: ")
            if pwd.lower() == 'q':
                return None
            if re.match(regExpStr, pwd) and len(pwd) >= minLen and len(pwd) <= maxLen:
                return pwd
            else:
                err= text_color(errTx,color=en_color.BRIGHT_RED)
    finally:
        restoreAndClearDown()

def get_pwd_confirm(make_cls:bool=False, minMessageWidth:int=0) -> str:
    """Požadavek na zadání hesla s validací hesla a jeho potvrzení

    Parameters:
        make_cls (bool, optional): _description_. Defaults to False.
        minMessageWidth (int, optional): _description_. Defaults to 0.

    Returns:
        str: _description_
        None: pokud uživatel zadá 'q' pro ukončení
    """
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth    
    
    while True:
        password = get_pwd(text_color(TXT_INPUT_NEW_PWD,color=en_color.BRIGHT_CYAN),make_cls, minMessageWidth)
        if password == None:
            return None
        confirm_password = get_pwd(text_color(TXT_INPUT_PWD_AGAIN,color=en_color.BRIGHT_GREEN),make_cls, minMessageWidth)
        if confirm_password == None:
            return None
        if password == confirm_password:
            break
        else:
            print( text_color(TXT_SSMD_ERR20,color=en_color.BRIGHT_RED) )
    return password

def get_port(make_cls:bool=False, minMessageWidth:int=0) -> int:
    """Čeká na zadání portu, validuje ho a vrací
    
    Parameters:
        make_cls (bool): pokud je True, tak se před zadáním smaže obrazovka
        minMessageWidth (int): minimální šířka zprávy
        
    Returns:
        int: číslo portu        
    """
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth    
    
    return get_input(
        TXT_INPUT_PORT,
        False,
        validate_port,
        0,
        make_cls,
        TXT_SSMD_ERR21,
        TXT_SSMD_PORT_REANGE,
        minMessageWidth
    )

# využívá bcrypt
def hash_password(password: str) -> str:
    # Vygenerování salt
    salt = bcrypt.gensalt()

    # Hash-ování hesla, heslo musí být bytes
    password = password.encode('utf-8')
    hashed = bcrypt.hashpw( password , salt)
    
    return hashed.decode('utf-8')
     
def setMinMessageWidth(width:int) -> None:
    """Nastaví minimální šířku zprávy pro vstupní funkce"""
    if not isinstance(width, int):
        raise ValueError("Parameter width must be integer")
    global _minMessageWidth
    _minMessageWidth=width

def getMinMessageWidth() -> int:
    """Vrátí minimální šířku zprávy pro vstupní funkce"""
    return _minMessageWidth
        
def anyKey(RETURN_KeyOny:bool=False, cls:bool=False,minMessageWidth:int=0) -> None:
    """ Čeká na stisk klávesy nebo RETURN v závislosti na volbě, nevyužívá input
    - returnKeyOny: bool - pokud je True, tak se čeká na stisk klávesy RETURN, jinak na jakoukoliv klávesu
    - cls: bool - pokud je True, tak se před čekáním smaže obrazovka
    """
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth
    
    if cls:
        cls()
    if RETURN_KeyOny:
        printBlock([TXT_INPUT_RETURNKEY], [], "*", 3, "", False,min_width=minMessageWidth)
    else:
        printBlock([TXT_INPUT_ANYKEY], [], "*", 3, "", False,min_width=minMessageWidth)
    
    while True:
        c=getKey(ENTER_isExit=True)
        if RETURN_KeyOny:
            if c is True:
                break
        else:
            if c is not None:
                break     
        
def confirm(msg: str, make_cls:bool=False,minMessageWidth:int=0, processingText:str|None=None) -> bool:
    """ Čeká na potvrzení pomocí klávesy Y nebo N
    
    Parameters:
        msg (str): zpráva která se zobrazí uživateli
        make_cls (bool): pokud je True, tak se před zobrazením smaže obrazovka
        minMessageWidth (int): minimální šířka zprávy
        processingText (str|None): okamžitá odezva po přijatém Y/N. None použije
            TXT_PROCESSING_CHOICE, prázdný string odezvu vypne. Podporuje
            {value} i alias %v%.
    Returns:
        bool: True pokud bylo potvrzeno, jinak False
    
    """
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth    
    
    if make_cls:
        cls()
    i=[
        msg,
        ' - '+ text_color(confirm_choices[0][0].upper()+' = '+confirm_choices[0][1], color=en_color.BRIGHT_GREEN),
        ' - '+ text_color(confirm_choices[1][0].upper()+' = '+confirm_choices[1][1], color=en_color.BRIGHT_YELLOW)
    ]
    printBlock(i, [], "-", 3, "", False,min_width=minMessageWidth)
    
    ch = getKey(forKeys=confirm_choices[0][0]+confirm_choices[1][0])
    ch=ch.strip().lower()
    accepted = ch == confirm_choices[0][0].lower()
    selected_label = confirm_choices[0][1] if accepted else confirm_choices[1][1]
    progress = TXT_PROCESSING_CHOICE if processingText is None else processingText
    print_processing_status(progress, selected_label)
    return accepted

class select_item:
    """Položka pro výběr z více možností pro funkci select
    """
    
    label: str = ""
    """Zobrazený popisek položky"""
    
    choice: str = ""
    """sekvence k vybrání, max 8 znaků  
    pokud nezadáme, tzn necháme "", tak se k položce vygeneruje číselné choice
    """
    
    data: Any = None
    """Data která jsou spojená s položkou, ať už je to str, int, dict, list, tuple
    nebo jiný objekt
    
    """
    
    still: bool = False
    """Always show this action at its source position, outside paging and F3."""

    atRight: str = ""
    """Short public value displayed on the right, searched only in FULL mode."""

    def __init__(self, label: str, choice: str = "", data: Any = None,
                 still: bool = False, atRight: str = "") -> None:
        self.label=label
        self.choice=choice
        self.data=data
        self.still = still
        self.atRight = atRight

class selectReturn:
    """Výsledek funkce select"""
    
    item: c_menu_item | None = None
    """Vybraná položka"""
    
    calcWidth: int = 0
    """Vypočítaná šířka menu - zprávy, pokud je přesaženo minWidth
    """
    
    def __init__(self, item: c_menu_item | None, calcWidth: int) -> None:
        self.item=item
        self.calcWidth=calcWidth

def select(
    msg: Union[str|None],
    items: list[select_item | c_menu_item | None],
    minMessageWidth:int=0,
    title:Union[str,c_menu_block_items]=TXT_SELECT_TITLE,
    subTitle:Union[str,"c_menu_block_items"]="",
    processingText:str|None=None,
    itemsOnPage:int=0,
    refreshItems: Callable[[], list[select_item | c_menu_item | None]] | None = None,
    filterMatch: Callable[[c_menu_item, MenuFilter], bool] | None = None,
    filterScope: FilterScope = FilterScope.FULL,
) ->selectReturn:
    """Zobrazí seznam položek a čeká na výběr jedné z nich  
    POZOR, protože využívá menu, tak maže obrazovku
    
    Parameters:
        msg (str|None): zpráva která se zobrazí nad seznamem položek  
            pokud je None, tak se nezobrazí žádná zpráva
        items: seznam položek. Při stránkování zůstávají položky se still=True
            na každé stránce ve vstupním pořadí mimo filtr F3 a limit stránky.
            - class select_item
            - None - pro oddělovač
            - class c_menu_title_label - vytváří se centrovaný text bez výběru
            - c_menu_item bez choice a callbacku - informační řádek, nikdy se nevrací jako výběr
        minMessageWidth (int): minimální šířka zprávy
        title (Union[str,"c_menu_block_items"]): titulek menu, může být i c_menu_block_items pro víceřádkový titulek
        subTitle (Union[str,"c_menu_block_items"]): podtitulek menu, může být i c_menu_block_items pro víceřádkový podtitulek
        processingText (str|None): okamžitá odezva po přijatém výběru. None použije
            TXT_PROCESSING_CHOICE, prázdný string ji vypne. {value}/%v% = label.
        itemsOnPage (int): 0 zachovává původní nestránkovaný výběr. 1–100
            zapíná stránkování a fulltext bez diakritiky (re: pro regulární výraz).
            PgUp/PgDn listují stránkami nebo rotují výběr na jediné stránce.
            Home/End přejdou na krajní stránky, F3 filtruje, F5 obnoví nabídku.
            Čísla/choice a data položek zůstávají stabilní při filtrování.
        refreshItems (Callable|None): volitelný provider nových položek při F5.
            Zachová filtr a platnou stránku; běžná navigace provider nevolá.
        filterMatch: vlastní shoda při aktivním F3 filtru má přednost před filterScope.
        filterScope: FULL zahrne i atRight, BODY hledá jen v popisku či sloupcích tabulky.

    Returns:
        selectReturn: item obsahuje vybraný c_menu_item nebo None při zrušení.
        
    Raises:
        ValueError: pokud je některá položka v seznamu jiného typu než select_item
        
    Example:
        ```python
        x=select("Testovací select",[
            select_item("První",data="první výběr"),
            select_item("Druhý","dru",data="druhý výběr"),
        ],80)
        print(x.item.data if x.item else "ESC, nebylo nic vybráno")
        
        # nebo
        x.item.choice obsahuje vybranou klávesovou sekvenci
        x.item.data je None nebo data spojená s položkou, ale musí být zadána při vytváření položky tzn
            select_item("Druhý","dru",data="druhý výběr"),
            select_item("Druhý","dru",data=15),
            select_item("Druhý","dru",data={"klic":"hodnota"}), atd.
        ```
    """
    from .c_menu import c_menu,c_menu_item,onSelReturn,c_menu_block_items,c_menu_title_label
    if filterMatch is not None and not callable(filterMatch):
        raise ValueError('filterMatch must be callable or None')
    if refreshItems is not None and not callable(refreshItems):
        raise ValueError('refreshItems must be callable or None')
    if type(itemsOnPage) is not int or not 0 <= itemsOnPage <= 100:
        raise ValueError("itemsOnPage must be an integer from 0 to 100")
    reset()
    if not isinstance(items, list):
        raise ValueError("Parameter items must be list of select_item")
    if len(items) == 0:
        raise ValueError("Parameter items must contain at least one select_item")
    
    if not isinstance(title, (str, c_menu_block_items)):
        raise ValueError("Parameter title must be str or list[c_menu_block_items]")
    
    if isinstance(subTitle, str) and subTitle:
        subTitle= c_menu_block_items([subTitle])
    elif not subTitle:
        subTitle=c_menu_block_items()
    if not isinstance(subTitle, c_menu_block_items):
        raise ValueError("Parameter subTitle must be str or list[c_menu_block_items]")
    
    if not isinstance(msg, str) and msg:
        raise ValueError("Parameter msg must be str")
    subTitle.append(msg)
    
    if not minMessageWidth:
        minMessageWidth=_minMessageWidth    
    
    def prepare_items(sourceItems: list[select_item | c_menu_item | None]) -> list[c_menu_item | None]:
        if not isinstance(sourceItems, list):
            raise ValueError('refreshItems must return a list')
        cnt=0
        menuItems = []
        for i in range(len(sourceItems)):
            if isinstance(sourceItems[i], select_item):
                if not isinstance(sourceItems[i].choice, str):
                    sourceItems[i].choice = ""
                else:
                    sourceItems[i].choice = sourceItems[i].choice.strip()
                # max 8 znaků
                if len(sourceItems[i].choice) > 8:
                    sourceItems[i].choice = sourceItems[i].choice[:8]

                if not sourceItems[i].choice:
                    sourceItems[i].choice = str(cnt+1)
                    cnt+=1
                if not isinstance(sourceItems[i].label, str):
                    raise ValueError(f"Item at index {i} has not label")
                menuItems.append( c_menu_item(
                    sourceItems[i].label,
                    sourceItems[i].choice,
                    lambda f: onSelReturn(endMenu=True),
                    data=sourceItems[i].data,
                    atRight=sourceItems[i].atRight,
                    processingText="",
                    still=sourceItems[i].still,
                ))
            elif sourceItems[i] is None:
                menuItems.append( None )
            elif isinstance(sourceItems[i], c_menu_title_label):
                menuItems.append( sourceItems[i] )
            elif (
                isinstance(sourceItems[i], c_menu_item)
                and not sourceItems[i].choice and sourceItems[i].onSelect is None
                and sourceItems[i].onAfterSelect is None
            ):
                menuItems.append(sourceItems[i])
            else:
                raise ValueError(f"Item at index {i} is not a selection or informational row")
        return menuItems

    menuItems = prepare_items(items)
        
    if itemsOnPage:
        class _PagedSelect(c_menu):
            """Private c_menu adapter; select() remains the only public API."""

            def __init__(self) -> None:
                super().__init__([], minMessageWidth, True, False, title, subTitle)
                self.page = 0
                self.pages = 1
                self.pattern = None
                self.accepted: c_menu_item | None = None
                self.rows = tuple(menuItems)
                for row in self.rows:
                    if isinstance(row, c_menu_item) and row.enabled and row.choice:
                        row.onSelect = self.accept
                for key, action in (
                    (TerminalKey.PAGE_UP.value, self.previous_page),
                    (TerminalKey.PAGE_DOWN.value, self.next_page),
                    (TerminalKey.HOME.value, self.first_page),
                    ("\x1bOH", self.first_page),
                    ("\x1b[1~", self.first_page),
                    (TerminalKey.END.value, self.last_page),
                    ("\x1bOF", self.last_page),
                    ("\x1b[4~", self.last_page),
                ):
                    self.keyBind(key, action)
                self.bind_filter()

            def onShowMenu(self) -> None:
                # Positions preserve interleaved sections and equal-looking rows with different data.
                fixed: list[int] = []
                moving: list[int] = []
                empty_at: int | None = None
                for index, row in enumerate(self.rows):
                    if row is not None and row.hidden:
                        continue
                    if row is not None and row.still:
                        fixed.append(index)
                        continue
                    if empty_at is None:
                        empty_at = len(fixed)
                    if self.pattern is not None:
                        if row is None or isinstance(row, c_menu_title_label):
                            continue
                        if not self.filter_matches(row):
                            continue
                    moving.append(index)
                total = len(moving)
                self.pages = max(1, (total + itemsOnPage - 1) // itemsOnPage)
                self.page = min(self.page, self.pages - 1)
                start = self.page * itemsOnPage
                end = min(start + itemsOnPage, total)
                self.menu = [self.rows[i] for i in sorted(fixed + moving[start:end])]
                if not total and (empty_at is not None or not fixed):
                    self.menu.insert(empty_at or 0, c_menu_item(TXT_SELECT_NO_MATCHES))
                self.afterMenu = self._footer(start, end, total)

            def _footer(self, start: int, end: int, total: int) -> list[str]:
                active_filter = ""
                if self.pattern is not None:
                    expression = text_remove_terminal_ASCII_ESC(self.pattern.pattern)
                    if len(expression) > 32:
                        expression = expression[:31] + "…"
                    active_filter = " " + text_color(expression, en_color.BRIGHT_YELLOW)
                keys = TXT_SELECT_NAVIGATION.format(
                    f3=text_color("F3", en_color.BRIGHT_CYAN),
                    f5=text_color("F5", en_color.BRIGHT_CYAN),
                    active=active_filter,
                )
                if self.pages == 1:
                    return ["-", f"{TXT_SELECT_COUNT} {total}    {keys}"]
                page = text_color(f"{self.page + 1}/{self.pages}", en_color.BRIGHT_YELLOW, bold=True)
                span = TXT_SELECT_RANGE.format(first=start + 1, last=end, total=total)
                back = text_color("Home  PgUp", en_color.BRIGHT_CYAN if start else en_color.BRIGHT_BLACK)
                forward = text_color("PgDn  End", en_color.BRIGHT_CYAN if end < total else en_color.BRIGHT_BLACK)
                return ["-", f"{TXT_SELECT_PAGE} {page}    {span}    {back}  {forward}", keys]

            def onRefresh(self) -> None:
                if refreshItems is None:
                    return
                # Prepare atomically; on error the existing rows/filter survive.
                rows = tuple(prepare_items(refreshItems()))
                for row in rows:
                    if isinstance(row, c_menu_item) and row.enabled and row.choice:
                        row.onSelect = self.accept
                self.rows = rows
                self._selectedItem = None

            def refresh_page(self, page: int) -> None:
                self.page = max(0, min(page, self.pages - 1))
                self._selectedItem = None
                self.menuRecycle = True

            def previous_page(self, _item: c_menu_item | None) -> None:
                if self.pages == 1:
                    self.nextItem(False)
                elif self.page > 0:
                    self.refresh_page(self.page - 1)

            def next_page(self, _item: c_menu_item | None) -> None:
                if self.pages == 1:
                    self.nextItem(True)
                elif self.page + 1 < self.pages:
                    self.refresh_page(self.page + 1)

            def first_page(self, _item: c_menu_item | None) -> None:
                self.refresh_page(0)

            def last_page(self, _item: c_menu_item | None) -> None:
                self.refresh_page(self.pages - 1)

            def filter_matches(self, item: c_menu_item) -> bool:
                if filterMatch is not None and isinstance(self.pattern, MenuFilter):
                    return filterMatch(item, self.pattern)
                return super().filter_matches(item)

            def on_filter_changed(self) -> None:
                self.refresh_page(0)

            def accept(self, item: c_menu_item) -> onSelReturn | None:
                if not item.enabled or not item.choice:
                    return None
                self.accepted = item
                return onSelReturn(endMenu=True)

        m = _PagedSelect()
        m.filterScope = filterScope
        error = m.run()
        selected = m.accepted if error is None else None
    else:
        m=c_menu(menuItems,minMessageWidth,True,False,title,subTitle)
        m.filterScope = filterScope
        if refreshItems is not None:
            def refresh_plain() -> None:
                m.menu = prepare_items(refreshItems())
                m._selectedItem = None
            m.onRefresh = refresh_plain
        m.run()
        selected = m.getLastSelItem()
    width = m.getCalcWidth()
    reset()
    if selected is not None:
        progress = TXT_PROCESSING_CHOICE if processingText is None else processingText
        print_processing_status(progress, selected.label)
    return selectReturn(selected,width)

def normalize_ip_cidr(value: str) -> str:
    """Normalize one IPv4/IPv6 address or CIDR to canonical network notation.

    Bare addresses become /32 (IPv4) or /128 (IPv6). CIDRs with host bits are
    normalized to their network address. Raises ValueError for invalid input.
    """
    if not isinstance(value, str):
        raise ValueError("IP/CIDR value must be string")
    raw = value.strip()
    if not raw:
        raise ValueError("IP/CIDR value must not be empty")
    try:
        return str(ip_network(raw, strict=False))
    except ValueError as exc:
        raise ValueError(f"Invalid IP/CIDR: {value}") from exc


def edit_ip_cidr_list(
    values,
    *,
    title: str = TXT_IPCIDR_EDITOR_TITLE,
    allowEmpty: bool = True,
    minMessageWidth: int = 0,
) -> tuple[str, ...] | None:
    """Interactively edit an ordered IPv4/IPv6 CIDR collection.

    The editor owns only interaction and normalization. It does not persist
    anything. Save returns the normalized tuple; ESC/cancel returns None.
    """
    if isinstance(values, (str, bytes)) or values is None:
        raise ValueError("values must be an iterable of IP/CIDR strings")
    if not isinstance(title, str):
        raise ValueError("title must be string")
    if not isinstance(allowEmpty, bool):
        raise ValueError("allowEmpty must be bool")
    if (minMessageWidth := JBJH.is_int(minMessageWidth)) is None or minMessageWidth < 0:
        raise ValueError("minMessageWidth must be non-negative integer")

    working: list[str] = []
    seen: set[str] = set()
    for raw in values:
        normalized = normalize_ip_cidr(raw)
        if normalized not in seen:
            seen.add(normalized)
            working.append(normalized)

    while True:
        rows: list[select_item] = [
            select_item(value, str(index), ("entry", index))
            for index, value in enumerate(working)
        ]
        if rows:
            rows.append(None)
        rows.extend([
            select_item(TXT_IPCIDR_ADD, "a", ("add", None)),
            select_item(TXT_IPCIDR_DELETE, "d", ("delete", None)),
            select_item(TXT_IPCIDR_SAVE, "s", ("save", None)),
        ])

        selected = select(
            TXT_IPCIDR_EDITOR_HELP,
            rows,
            minMessageWidth=minMessageWidth,
            title=title,
            processingText="",
        ).item
        if selected is None:
            return None

        action, index = selected.data
        if action == "entry":
            continue

        if action == "add":
            value = get_input(
                TXT_IPCIDR_ADD_PROMPT,
                False,
                lambda raw: _is_valid_ip_cidr(raw),
                0,
                False,
                TXT_IPCIDR_INVALID,
                TXT_IPCIDR_ADD_NOTE,
                minMessageWidth,
            )
            if value is None:
                continue
            normalized = normalize_ip_cidr(value)
            if normalized in seen:
                print(text_color(
                    TXT_IPCIDR_DUPLICATE.format(value=normalized),
                    color=en_color.BRIGHT_YELLOW,
                ))
                anyKey()
                continue
            seen.add(normalized)
            working.append(normalized)
            continue

        if action == "delete":
            if not working:
                print(text_color(TXT_IPCIDR_EMPTY, color=en_color.BRIGHT_YELLOW))
                anyKey()
                continue
            target = select(
                TXT_IPCIDR_DELETE_PROMPT,
                [
                    select_item(value, str(idx), idx)
                    for idx, value in enumerate(working)
                ],
                minMessageWidth=minMessageWidth,
                title=title,
                processingText="",
            ).item
            if target is None:
                continue
            idx = int(target.data)
            removed = working.pop(idx)
            seen.discard(removed)
            continue

        if action == "save":
            if not working and not allowEmpty:
                print(text_color(
                    TXT_IPCIDR_EMPTY_NOT_ALLOWED,
                    color=en_color.BRIGHT_RED,
                ))
                anyKey()
                continue
            return tuple(working)


def _is_valid_ip_cidr(value: str) -> bool:
    try:
        normalize_ip_cidr(value)
        return True
    except (TypeError, ValueError):
        return False


def inputCliSize(
    minSize:Union[int|str]=1,
    maxSize:Optional[Union[int|str]]=None,
    inMiB:bool=False,
    clearScreen:bool=False,
    minMessageWidth:int=0
)-> Union[cliSize,None]:
    """Interaktivní zadání velikosti pro CLI příkazy tzn jako '512M', '1G', atd.  
    **POZOR vždy zpracovává base 1024, tzn. i když zadáváme '1MB' tak to bere jako 1 MiB (1024*1024 bytes)**  
    JEdná se o CLI nástroj a tak je to historicky takto nastaveno že 1MB = 1MiB = 1024*1024 bytes  
    tak jak se to historicky v CLI používal a používá. Protože aktuálně se v literatuře a na webu používá  
    MiB pro base 1024 a MB pro base 1000, ale v CLI nástrojích se to takto nepoužívá.
    
    Args:
        minSize (int|str): Minimální velikost v bytech
        maxSize (Optional[int|str]): Maximální velikost v bytech, pokud je None, tak není omezená
        inMiB (bool): platí jen pokud je vstup minSize nebo maxSize int  
            - pokud je True, tak se bere int jako MiB (base 1024)
            - pokud je False, tak se bere int jako byty
        clearScreen (bool): Pokud je True, smaže obrazovku před zadáním.
        minMessageWidth (int): Minimální šířka zprávy.
    Returns:
        cliSize: Objekt cliSize reprezentující zadanou velikost.
        None pokud uživatel zruší zadání.
    """
    if not isinstance(minSize, (int, str)):
        raise ValueError(TXT_INP_CLI_ERR_01)
    if maxSize is not None and not isinstance(maxSize, (int, str)):
        raise ValueError(TXT_INP_CLI_ERR_02)
    
    minSize= cliSize(minSize, inMiB).inBytes
    maxSize=None if maxSize is None else cliSize(maxSize,inMiB).inBytes
    
    minSize = max(0, minSize)
    maxSize = maxSize if isinstance(maxSize, int) and maxSize >= minSize else None
    
    prompt =  f"{TXT_INP_CLI_SIZE_001}"
    prompt += f"\n{TXT_INP_CLI_SIZE_MIN}: {cliSize(minSize)}"
    if maxSize is not None:
        prompt += f"  |  {TXT_INP_CLI_SIZE_MAX}: {cliSize(maxSize)}"
            
    while True:        
        x=get_input(
            prompt,
            False,
            re.compile(r"^(\d+)([MKGTP]?)$"),
            0,
            clearScreen,
            TXT_INP_CLI_ERR,
            minMessageWidth=minMessageWidth
        )
        if x is None:
            return None, None
        n=cliSize(x)
        v=n.inBytes
        if v < minSize :
            print( text_color( TXT_INP_CLI_ERR_MIN.format(minSize=cliSize(minSize),size=n) , color=en_color.RED) )
            anyKey()
            continue
        if maxSize is not None and v > maxSize:
            print( text_color( TXT_INP_CLI_ERR_MAX.format(maxSize=cliSize(maxSize),size=n) , color=en_color.RED) )
            anyKey()
            continue
        
        return cliSize(x)

@dataclass(frozen=True)
class SelectCheckResult:
    selected: tuple[str, ...]
    saved: bool


def select_check(
    message: str,
    choices: list[select_item],
    current: tuple[str, ...],
    *,
    title: str,
    save_label: str,
    clear_label: str,
    width: int = 0,
    context: Callable[[tuple[str, ...]], c_menu_block_items] | None = None,
    manage_label: str | None = None,
) -> SelectCheckResult | None:
    """Use select() to edit ordered checkboxes identified by select_item.data.

    Choice data must be unique strings. Esc discards the temporary selection;
    the optional manage action exits without accepting it.
    """
    keys = tuple(item.data for item in choices)
    if any(not isinstance(key, str) for key in keys) or len(set(keys)) != len(keys):
        raise ValueError("Checkbox choices must have unique string data")
    selected = set(current) & set(keys)
    while True:
        ordered = tuple(key for key in keys if key in selected)
        options = [
            select_item(f"[{'x' if item.data in selected else ' '}] {item.label}",
                        str(index), ("toggle", item.data))
            for index, item in enumerate(choices, 1)
        ]
        options.extend([
            select_item(save_label, "s", ("save", "")),
            select_item(clear_label, "c", ("clear", "")),
        ])
        if manage_label is not None:
            options.append(select_item(manage_label, "m", ("manage", "")))
        result = select(message, options, width, title=title,
                        subTitle=context(ordered) if context else "", processingText="")
        if not result or result.item is None:
            return None
        action, key = result.item.data
        if action in ("save", "manage"):
            return SelectCheckResult(ordered, action == "save")
        if action == "clear":
            selected.clear()
        else:
            selected.symmetric_difference_update({key})


def selectDir(
        dir:str|None,
        message:str|list|c_menu_block_items|None=None,
        hidden:bool=False,
        lockToDir: None|str|Path = None,
        minMenuWidth:int|None=None,
        filterList:Optional[Union[str, re.Pattern,]]=None,
        onShowMenuItem:Optional[Callable[[c_fs_itm,str,str],tuple[str,str]]]=None,
        onSelectItem:Optional[Callable[[Path],Union[onSelReturn|None|bool]]]=None,        
    )->Path|None:
    """Zobrazí dialog pro výběr adresáře.
    
    Args:
        dir (str|None): počáteční adresář, pokud None, použije se aktuální adresář.
        hidden (bool): pokud je True, zobrazí i skryté soubory a adresáře.
        lockToDir (None|str|Path): Pokud je zadáno, bude uživatel uzamčen do tohoto adresáře a tím se z něj stane root
            - cesta je ale vždy vrácena jako absolutní až do fyzickkého rootu systému.  
            - Nahrazuje chRoot.
        minMenuWidth (int|None): Minimální šířka menu.
        filterList (Optional[Union[str, re.Pattern]]): Volitelný filtr pro názvy položek.
        message (str|list|c_menu_block_items|None): Volitelná zpráva/y k zobrazení pod titulkem menu.
        onShowMenuItem (Optional[Callable[[c_fs_itm,str,str],tuple[str,str]]]): Volitelná funkce pro úpravu zobrazení položky.
            - Funkce přijímá parametry: `fn(pth:c_fs_itm, lText:str, rText:str) -> tuple[lText:str, rText:str]`
                - pth (c_fs_itm): Položka souborového systému
                - lText (str): Levý text položky
                - rText (str): Pravý text položky
            - Funkce vrací tuple s upraveným levým a pravým textem položky.
        onSelectItem (Optional[Callable[[Path],Union[onSelReturn|None|bool]]]): Volitelná funkce pro zpracování výběru položky.
            - Funkce přijímá parametr: `fn(Path:pth) -> Union[onSelReturn|None|bool]`
                - pth (Path): Cesta vybrané položky
            - Funkce vrací:
                - onSelReturn: endMenu se ignoruje
                    - pokud je objek ve stavu `ok` tak se menu ukončí že je vybraný item ok
                    - pokud je objekt ve stavu `error` tak se zobrazí error s textem v err                    
                    - používáme pokud chceme vrátit zprávu v msg nebo nahlásit error s textem v err
                - None: Pro pokračování v menu bez změny.
                - bool: Pokud
                    - True, menu se ukončí výběrem položky
                    - False, menu pokračuje bez změny.                    
    
    Returns:
        Path|None: vybraný adresář nebo None pokud bylo zrušeno.
    """
    startDir=Path(os.getcwd()).resolve() if dir is None else Path(dir).resolve()
    m=fs_menu(
        startDir,
        e_fs_menu_select.dir,
        hidden,
        lockToDir=lockToDir,
        minMenuWidth=minMenuWidth,
        filterList=filterList,
        message=message,
        onShowMenuItem=onShowMenuItem,
        onSelectItem=onSelectItem
    )
    if er:=m.run() is None:
        s=m.getLastSelItem()
        if not s is None and not s.data is None:
            x:c_fs_itm=s.data
            return Path(x.path).resolve()
        else:
            return None
    else:
        print(f"[ERROR] Chyba při výběru adresáře: {er.err}")
        return None

def selectFile(
        dir:str|None,
        message:str|list|c_menu_block_items|None=None,
        hidden:bool=False,
        lockToDir: None|str|Path = None,
        minMenuWidth:int|None=None,
        filterList:Optional[Union[str, re.Pattern]]=None,
        onShowMenuItem:Optional[Callable[[c_fs_itm,str,str],tuple[str,str]]]=None,
        onSelectItem:Optional[Callable[[Path],Union[onSelReturn|None|bool]]]=None,        
    )->Path|None:
    """Zobrazí dialog pro výběr souboru.
    
    Args:
        dir (str|None): počáteční adresář, pokud None, použije se aktuální adresář.
        hidden (bool): pokud je True, zobrazí i skryté soubory a adresáře.
        lockToDir (None|str|Path): Pokud je zadáno, bude uživatel uzamčen do tohoto adresáře a tím se z něj stane root
            - cesta je ale vždy vrácena jako absolutní až do fyzickkého rootu systému.  
            - Nahrazuje chRoot.
        minMenuWidth (int|None): Minimální šířka menu.
        filterList (Optional[Union[str, re.Pattern]]): Volitelný filtr pro názvy položek.
        onShowMenuItem (Optional[Callable[[c_fs_itm,str,str],tuple[str,str]]]): Volitelná funkce pro úpravu zobrazení položky.
            - Funkce přijímá parametry: `fn(itm:c_fs_itm, lText:str, rText:str) -> tuple[lText:str, rText:str]`
                - itm (c_fs_itm): Položka souborového systému
                - lText (str): Levý text položky
                - rText (str): Pravý text položky
            - Funkce vrací tuple s upraveným levým a pravým textem položky.
        onSelectItem (Optional[Callable[[Path],Union[onSelReturn|None|bool]]]): Volitelná funkce pro zpracování výběru položky.
            - Funkce přijímá parametr: `fn(pth:Path) -> Union[onSelReturn|None|bool]`
                - pth (Path): Cesta vybrané položky
            - Funkce vrací:
                - onSelReturn: endMenu se ignoruje
                    - pokud je objek ve stavu `ok` tak se menu ukončí že je vybraný item ok
                    - pokud je objekt ve stavu `error` tak se zobrazí error s textem v err                    
                    - používáme pokud chceme vrátit zprávu v msg nebo nahlásit error s textem v err
                - None: Pro pokračování v menu bez změny.
                - bool: Pokud
                    - True, menu se ukončí výběrem položky
                    - False, menu pokračuje bez změny.                    

    Returns:
        Path|None: vybraný soubor nebo None pokud bylo zrušeno.
    """
    startDir=Path(os.getcwd()).resolve() if dir is None else Path(dir).resolve()
    m=fs_menu(
        startDir,
        e_fs_menu_select.file,
        hidden,
        lockToDir=lockToDir,
        minMenuWidth=minMenuWidth,
        filterList=filterList,
        message=message,
        onShowMenuItem=onShowMenuItem,
        onSelectItem=onSelectItem
    )
    if er:=m.run() is None:
        s=m.getLastSelItem()
        if not s is None and not s.data is None:
            x:c_fs_itm=s.data
            return Path(x.path).resolve()
        else:
            return None
    else:
        print(f"[ERROR] Chyba při výběru souboru: {er.err}")
        return None
