# cspell:ignore updatovat,otrimovaná,otrimujeme,CHCS

from .helper import loadLng
from .lng.default import * 
import json,sys
import re
import unicodedata
loadLng()

from typing import Callable, Any, Union, List, Tuple
import traceback
from .term import TerminalKey, getKey,text_inverse,text_remove_terminal_ASCII_ESC,cls, text_color, en_color, print_processing_status
from .helper import constrain
from .table import RenderedTableRow
from time import sleep, monotonic
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum

from .helper import getLogger
log = getLogger(__name__)

_lineCharList = "*-._+=~"
_bracket_pairs = {"(": ")", "[": "]", "{": "}", "<": ">","/":"/","\\":"\\","|":"|"}

"""
Základní menu pro konzolové aplikace, založené na psané volbě klávesou od jednoho znaku

klávesy k registraci např:
    - '\x1b[2~' = Insert
    - '\x1b[3~' = Delete
    - '\x1b[5~' = Page Up
    - '\x1b[6~' = Page Down
    - '\x1b[H'  = Home
    - '\x1b[F'  = End
    - '\x1b[C'  = šipka vpravo
    - '\x1b[D'  = šipka vlevo
    
    Funkční klávesy:
    - '\x1bOP'  = F1
    - '\x1bOQ'  = F2
    - '\x1bOR'  = F3
    - '\x1bOS'  = F4
    - '\x1b[15~' = F5
    - '\x1b[17~' = F6
    - '\x1b[18~' = F7
    - '\x1b[19~' = F8
    - '\x1b[20~' = F9
    - '\x1b[21~' = F10
    - '\x1b[23~' = F11
    - '\x1b[24~' = F12

"""

class onSelReturn:
    err: str
    """ Pokud nastavíme tak chybová hláška, která se zobrazí po skončení funkce onSelect """

    ok: str
    """ Pokud nastavíme, zobrazí se pod menu jako informativní hláška """

    data: Any
    """ Data, která se předají do funkce onAfterSelect """

    endMenu: bool
    """ Pokud je True, tak se menu ukončí """
    
    def __init__(self, err: str = "", ok: str = "", data: Any = None, endMenu: bool = False):
        self.err = err
        self.ok = ok
        self.data = data
        self.endMenu = endMenu
        
    def __repr__(self):
        r= "onSelReturn(err="+('ERR' if self.err else '')
        r+= ", ok="+('OK' if self.ok else '')
        r+= ", data="+str(self.data)
        r+= ", endMenu="+str(self.endMenu)
        r+= ")"
        return r
    
    def errRet(self, err:str, endMenu: bool = None) -> 'onSelReturn':
        """Nastaví chybovou hlášku a vrátí self pro řetězení
        
        Parameters:
            err (str): chybová hláška
            
        Returns:
            onSelReturn: vrátí self
        """
        self.err=err
        if endMenu is not None:
            self.endMenu=endMenu        
        return self
    
    def okRet(self, ok:str, endMenu: bool = None) -> 'onSelReturn':
        """Nastaví ok hlášku a vrátí self pro řetězení
        
        Parameters:
            ok (str): ok hláška
            
        Returns:
            onSelReturn: vrátí self
        """
        self.ok=ok
        if endMenu is not None:
            self.endMenu=endMenu
        return self
    
    @property
    def hasError(self) -> bool:
        """Vrací True pokud je nastavena chybová hláška"""
        return bool(self.err)

def _filter_field(value: str) -> str:
    """Only our table renderer supplies public text beyond the visible label."""
    return value.search_text if isinstance(value, RenderedTableRow) else str(value)


def _fold_filter(value: str) -> str:
    """Fold display accents without changing regex escapes or interpreting data."""
    plain = text_remove_terminal_ASCII_ESC(value)
    return "".join(c for c in unicodedata.normalize("NFD", plain) if not unicodedata.combining(c))


class FilterScope(Enum):
    """Public text included in the default F3 match for a visible row."""

    BODY = "body"  # label or permitted formatted table cells
    FULL = "full"  # BODY plus the right-hand value


@dataclass(frozen=True)
class MenuFilter:
    """Match all space-separated terms in any order. re: selects regular expressions."""

    pattern: str
    terms: tuple[str, ...]
    regex: re.Pattern[str] | None = None

    @classmethod
    def compile(cls, query: str) -> "MenuFilter":
        expression = _fold_filter(query.strip())
        if expression.startswith("re:"):
            return cls(query, (), re.compile(expression[3:], re.IGNORECASE))
        # Keep existing anchored and character-class shortcuts. Plain addresses,
        # names and dotted version numbers are literal by default.
        if not any(c.isspace() for c in expression) and (
            expression.startswith("^") or expression.endswith("$") or "[" in expression or "|" in expression
        ):
            return cls(query, (), re.compile(expression, re.IGNORECASE))
        return cls(query, tuple(expression.casefold().split()))

    def search(self, text: str) -> bool:
        folded = _fold_filter(text).strip()
        if self.regex is not None:
            return self.regex.search(folded) is not None
        folded = folded.casefold()
        return all(word in folded for word in self.terms)


class c_menu_item:
    """ Třída reprezentující jednu položku menu """

    still: bool = False
    """Keep this row in its original position on every page, outside the data filter."""

    choice: str
    """ Klávesová zkratka pro tuto položku menu, například "s" """

    data: Any
    """ Data, která se předají do funkce onSelect """

    onSelect: Callable[["c_menu_item"],onSelReturn]
    """ Funkce, která se zavolá po stisknutí klávesy pro tuto položku menu,
    návratová hodnota z funkce je předána do funkce onAfterSelect
    
    Parameters:
        item (c_menu_item): vybraný item z menu
        
    Returns:
        onSelReturn: výstupní hodnota
    """

    onAfterSelect: Callable[[onSelReturn,"c_menu_item"], None]
    """ Funkce, která se zavolá po skončení funkce onSelect,
    návratová hodnota z funkce onSelect je předána do této funkce
    
    Parameters:
        ret (onSelReturn): návratová hodnota z funkce onSelect
        item (c_menu_item): vybraný item z menu
        
    Returns:
        None
    """

    enabled:bool
    """ Pokud je False, tak položka nereaguje """
    
    hidden:bool
    """ Pokud je True, tak položka není zobrazena """

    atRight:str
    """ Pokud je nastaveno, tak se zobrazí na pravé straně menu"""
    
    justifyLabel:str
    """ Default je 'l' i v případě chybné hodnoty, jinak:
    - l = left
    - r = right
    - c = center
    """
    
    isTitleInverse:bool
    """Pokud je True, tak nastavíme isTitle=True se label zobrazený jako titulek zobrazí inverzně"""
    
    clearScreenOnSelect:bool
    """Pokud je True, tak se po vybrání a spuštění Callable smaže obrazovka"""

    processingText:str|None
    """Text zobrazený okamžitě po platném výběru před voláním onSelect.

    None = zdědí default z c_menu.processingText, prázdný string = vypnuto.
    Podporuje {value} a kompatibilní alias %v% pro label zvolené položky.
    """

    _isTitle:bool
    """Pokud je True, tak je položka titulek - interní var pro property isTitle"""
    
    _label:str
    """ Zobrazený název položky menu - jednořádkový, například "Start service, interní var pro property label"""
    
    _minW:int
    """Minimální šířka položky menu, interní var pro property minW, interní var"""
    
    @property
    def minW(self):
        """Minimální šířka položky, bude doplněno mezerami na tuto šířku"""
        return self._minW
    
    @minW.setter    
    def minW(self, value):        
        if not value:
            value=0
        if not isinstance(value,int):
            value=int(value)
            
        if value<0:
            value=0
        if value>100:
            value=100
        self._minW = value
    
    @property
    def isTitle(self):
        """Vrací True pokud je položka titulek
        Nastavením property na true se položka změní na titulek tzn. bude inverzní s mezerami okolo
        a vynuluje se choice

        Returns:
            _type_: _description_
        """
        return self._isTitle
    
    @isTitle.setter
    def isTitle(self, value):
        if self._isTitle == value:
            return
        if not isinstance(value,bool):
            value=bool(value)
        self._isTitle = value
        if value:
            self.choice=""

    @property
    def label(self):
        """ Zobrazený název položky menu - jednořádkový, například "Start service  
        - pokud necháme prázdné tak z memu bude oddělovací prázdný řádek
        - pokud nastavíme na '-','=','+','_' 
        tak bude oddělovací čára z tohoto znaku v délce title obálky
        """        
        v = self._label
        
        if not v.strip():
            return ""
        
        # dekorace
        if self._isTitle:
            v = f".: {v} :."

        vis_len = len(text_remove_terminal_ASCII_ESC(v))
        width = max(vis_len + 2, self._minW)

        pad = width - vis_len
        left = pad // 2
        right = pad - left

        ch = "." if self._isTitle else " "
        j = str(self.justifyLabel).lower()

        if j == "r":
            v = f"{ch * pad}{v}"
        elif j == "c":
            v = f"{ch * left}{v}{ch * right}"
        else:  # left
            v = f"{v}{ch * pad}"

        if self._isTitle and self.isTitleInverse:
            v = text_inverse(v)

        return v
    
    @label.setter
    def label(self, value):
        """Nastaví label a upraví podle isTitle"""
        if not isinstance(value,str):
            value=str(value)
        # A clipped RenderedTableRow carries its complete formatted text, never raw data.
        self.filter_text: str = _filter_field(value)
        # remove cr lf tab vpodstatě
        value = ''.join([i for i in value if not i in ["\n\r\t"] ])
        self._label = value

    def __init__(
        self,
        label: str = "",
        choice: str = "",
        onSelect: Callable[[], None] = None,
        onAfterSelect: Callable[[], None] = None,
        data: Any = None,
        enabled:bool=True,
        hidden:bool=False,
        atRight:str="",
        isTitle:bool=False,
        labelJustify:str="l",
        minW:int=0,
        clearScreenOnSelect:bool=True,
        processingText:str|None=None,
        still: bool = False,
    ) -> None:
        if not isinstance(still, bool):
            raise TypeError("still must be a bool")
        self.still = still
        self._isTitle=False
        self._label=""
        self._minW=0        
        
        self.choice = choice
        self.data = data
        self.onSelect = onSelect
        self.onAfterSelect = onAfterSelect
        self.enabled=enabled
        self.hidden=hidden
        self.atRight=atRight
        self.justifyLabel=labelJustify
        self.isTitleInverse=False
        self.clearScreenOnSelect=clearScreenOnSelect
        if processingText is not None and not isinstance(processingText, str):
            processingText=str(processingText)
        self.processingText=processingText

        # settery
        self.label = label
        self.isTitle=isTitle
        self.minW=minW
        
    def __repr__(self):
        r= f"c_menu_item( '{self.label}'"
        r+= f", '{self.choice}'"
        r+= "" if not self.atRight else ", atRight='"+self.atRight+"'"
        r+= "" if not self.enabled else ", enabled"
        r+= "" if not self.hidden else ", hidden"
        r+= ")"
        return r

    def _get_callable_name(self, func):
        """Returns the name of the callable (function) if it exists, else None"""
        if func is None:
            return "None"
        return func.__name__ if hasattr(func, "__name__") else str(func)
    
    def __eq__(self, value):
        if isinstance(value, c_menu_item):
            x= self._getExStr()
            y= value._getExStr()
            return x == y
        return False
    
    def _getExStr(self):
        """Returns the string representation of the object"""
        return (
            f"{self.label} {self.choice} "
            f" {self._get_callable_name(self.onSelect)}"
            f" {self._get_callable_name(self.onAfterSelect)}"
            f" {self.enabled} {self.hidden} {self.atRight}"                        
        )
    
    def _xToString(self,data):
        """Returns JSON string representation of data for consistent comparison"""
        if data is None:
            return "None"
        if not data:
            return ""
        try:
            return json.dumps(self.data, sort_keys=True)
        except (TypeError, ValueError):
            return str(self.data)    

class c_menu_title_label(c_menu_item):
    """
    Nadpis pro menu sekci, pokud je použito tak je před a za vložena mezera
    """
    def __init__(self, label: str, still: bool = False) -> None:
        super().__init__(
            label,
            isTitle=True,
            labelJustify='c',
            minW=50,
            still=still,
        )

class c_menu_block_items:
    """ Třída reprezentující blok položek menu, který může být zobrazen pomocí 'printBlock'  
    lze použít call pro získání listu položek, tzn př.
        
        ```
        m=c_menu_block_items("a")
        print(m())
        ```
    """
    
    __rightBrackets:None|str|bool
    """
    - Pokud je nastaveno, tak se použije pro zobrazení pravého textu místo glob nastavení menu
    - False vypne zobrazení pravých závorek
    - None použije se globální nastavení menu
    """
    
    _l:List[Tuple[str,str]]
    """ Interní list položek menu, každá položka je tuple (levý text, pravý text) """
    
    def __init__(
        self,
        items:List[Union[str,Tuple[str,str],'c_menu_block_items']]=None,
        rightBrackets:None|str|bool=None,
        blockColor:Union[en_color,None]=None,
        blockInverse:bool=False,
    ):
        self.rightBrackets = rightBrackets
        self._l=[]
        self.blockColor=blockColor if isinstance(blockColor,en_color) else None
        self.blockInverse=bool(blockInverse)
        
                
        if items:
            self.extend(items)
        
    """ Inicializace c_menu_block_items
    Parameters:
        items (List[Union[str,Tuple[str,str],'c_menu_block_items']]): položky k přidání do bloku menu
        rightBrackets (None|str|bool): nastavení pravých závorek pro blok položek menu
            - Pokud None tak se použije globálního nastavení menu
            - Pokud False tak se pravé závorky nezobrazí
            - Jinak musí být zadán jeden znak jako pravá závorka
    """
    
    def __repr__(self):
        return self._l.__repr__()
    
    def _sanitizeItem(self,item:Union[str,Tuple[str,str]],boolNoError:bool=False) -> Tuple[str,str]:
        """Sanitizuje položku a vrátí tuple s dvěma hodnotami
        
        Parameters:
            item (Union[str,Tuple[str,str]]): položka ke zpracování, může být:
                - `str`, tak se použije (val,'')
                - `tuple`, tak se použije (val[0],val[1] nebo '' pokud je len 1), pokud je len nula tak se ignoruje
                - `list` = stejně jako tuple
                - ostatní hodnoty vyvolají chybu nebo vrátí prázdný tuple viz boolNoError
                - POZOR pokud je None tak se v menu přeskočí - prázdný řádkek
            boolNoError (bool): default(False) pokud je True, tak nevyvolává chybu, ale vrátí prázdný tuple
            
        Returns:
            Tuple[str,str]: výstupní hodnota
            
        Raises:
            ValueError: pokud je formát položky neplatný a boolNoError je False
        """
        if isinstance(item,str):
            return (item,"")
        elif isinstance(item, (tuple,list)):
            if len(item)>1 and isinstance(item[0],str) and isinstance(item[1],str):
                return item
            elif len(item)==1 and isinstance(item[0],str):
                return (item[0],"")
        if boolNoError:
            return ("","")
        raise ValueError("Invalid format of item")
    
    def clear(self) -> 'c_menu_block_items':
        """Vyčistí seznam
        """
        self._l.clear()
        return self
    
    def append(self,item:Union[str,Tuple[str,str]]) -> 'c_menu_block_items':
        """Přidá položku do seznamu
        
        Parameters:
            item (Union[str,Tuple[str,str]]): položka k přidání, může být:
                - `str`, tak se použije (val,'')
                - `tuple`, tak se použije (val[0],val[1] nebo '' pokud je len 1), pokud je len nula tak se ignoruje  
                    - pokud je val[1]=='c' tak se val[0] vycentruje (přidají se mezery okolo)
                - `list` = stejně jako tuple
                - None = Přeskočí se, vynechá se
                - ostatní hodnoty vyvolají chybu
        Returns:
            c_menu_block_items: vrátí instanci třídy
        """
        if item is None:
            return self
        self._l.append(self._sanitizeItem(item))
        return self
        
    def extend(self,items:Union[str,'c_menu_block_items',List[Union[str,Tuple[str,str]]]]) -> 'c_menu_block_items':
        """Přidá položky do seznamu
        
        Parameters:
            items (Union[str,'c_menu_block_items',List[Union[str,Tuple[str,str]]]): položky k přidání, může být:
                - `str`, tak se použije (val,'')
                - `tuple`, tak se použije (val[0],val[1] nebo '' pokud je len 1),
                    - pokud je len nula tak se ignoruje
                    - pokud je val[1]=='c' tak se val[0] vycentruje (přidají se mezery okolo)
                - `list` = stejně jako tuple
                - `c_menu_block_items` = jiný objekt c_menu_block_items, jeho obsah se přidá k tomuto objektu
                    včetně nastavení rightBrackets
                
        Returns:
            c_menu_block_items: vrátí instanci třídy
        
        """
        if isinstance(items,(list,tuple)):
            for item in items:
                self._l.append(self._sanitizeItem(item))            
            return self
        elif isinstance(items,c_menu_block_items):
            self._l.extend(items._l)
            self.__rightBrackets=items.rightBrackets
            self.blockColor=items.blockColor
            self.blockInverse=items.blockInverse
            return self
        elif isinstance(items,str):
            self._l.append((items,""))
            return self
        raise ValueError("Invalid format of items")
    
    
    @property
    def rightBrackets(self) -> None|str:
        """Vrací nastavení pravých závorek pro blok položek menu
        
        Returns:
            None|str: výstupní hodnota
        """
        return self.__rightBrackets
    
    @rightBrackets.setter    
    def rightBrackets(self, value:None|str):
        """Nastaví pravé závorky pro blok položek menu
        
        Parameters:
            value (None|str): vstupní hodnota 
               Pokud None tak se použije globálního nastavení menu, jinak je globální nastavení přepsáno tímto nastavením
        """
        if value is None:
            self.__rightBrackets = None
            return
        if value is False:
            self.__rightBrackets = False
            return
        if not isinstance(value,str):
            value=str(value)
        if len(value)!=1 or not value in _bracket_pairs.values():
            raise ValueError("Invalid format of rightBrackets")
        self.__rightBrackets = value
    
    def __iter__(self):
        return iter(self._l)
    
    def __len__(self):
        return len(self._l)
    
    def __getitem__(self,idx:int) -> Tuple[str,str]:
        return self._l[idx]
    
    def __setitem__(self,idx:int,item:Union[str,Tuple[str,str]]):
        self._l[idx]=self._sanitizeItem(item)
        
    def __delitem__(self,idx:int):
        del self._l[idx]
        
    def __call__(self, *args, **kwds):        
        """Vrátí list položek
        
        Parameters:
            *args: nepoužito
            **kwds: nepoužito            
            
        Returns:
            List[Tuple[str,str]]: výstupní hodnota
        """
        return self._l

@dataclass(frozen=True)
class MenuIdleState:
    """Snapshot while awaiting a menu key, after all callbacks finished.

    Every menu on the call stack must explicitly declare idleExitSafe=True.
    Editors can expose a computed property returning False while dirty.
    Exit hooks are checked again during unwind and can still veto closing.
    """

    menus: tuple["c_menu", ...]
    idle_seconds: float

    @property
    def safe_to_close(self) -> bool:
        return bool(self.menus) and all(
            menu.idleExitSafe is True for menu in self.menus
        )


@dataclass
class _MenuIdleSession:
    check: Callable[[MenuIdleState], bool] | None
    menus: list["c_menu"] = field(default_factory=list)


class _MenuIdleExit(BaseException):
    """Unwind to the root without running actions after nested run() calls."""


_idle_session: ContextVar[_MenuIdleSession | None] = ContextVar("menu_idle_session", default=None)


class c_menu:
    """ Třída reprezentující menu, doporučuje se extend s přepisem potřebných hodnot """

    pattern: MenuFilter | re.Pattern[str] | None = None
    _filter_scope: FilterScope = FilterScope.FULL

    _filter_prompt: str = ""
    _filter_note: str = ""

    def bind_filter(self, prompt: str = "", note: str = "") -> None:
        """Enable the common F3 action on menus that present filterable rows."""
        self._filter_prompt = prompt
        self._filter_note = note
        self.keyBind(TerminalKey.F3.value, self.set_filter)
        self.keyBind(TerminalKey.F3_ALT.value, self.set_filter)

    @property
    def filterText(self) -> str:
        return self.pattern.pattern if self.pattern is not None else ""

    @filterText.setter
    def filterText(self, query: str) -> None:
        self.pattern = MenuFilter.compile(query.strip()) if query.strip() else None

    @property
    def filterScope(self) -> FilterScope:
        """Which public fields F3 searches. FULL includes atRight by default."""
        return self._filter_scope

    @filterScope.setter
    def filterScope(self, scope: FilterScope) -> None:
        if not isinstance(scope, FilterScope):
            raise TypeError("filterScope must be a FilterScope")
        self._filter_scope = scope

    def filter_matches(self, item: c_menu_item) -> bool:
        """Override for domain-specific matching. Never index arbitrary item.data."""
        if item.hidden:
            return False
        if self.pattern is None:
            return True
        text = item.filter_text
        if self.filterScope is FilterScope.FULL and item.atRight:
            text += " " + _filter_field(item.atRight)
        return bool(self.pattern.search(text_remove_terminal_ASCII_ESC(text).strip()))

    def set_filter(self, _item: c_menu_item | None) -> onSelReturn | None:
        """Shared F3 prompt. ESC and invalid regex preserve the current view."""
        from .input import cls, get_input

        cls()
        value = get_input(self._filter_prompt or TXT_SELECT_FILTER_PROMPT,
                          accept_empty=True, maxLen=200, titleNote=self._filter_note)
        if value is None:
            return None
        try:
            self.filterText = value
        except re.error:
            return onSelReturn().errRet(TXT_SELECT_FILTER_INVALID)
        self.on_filter_changed()
        return None

    def on_filter_changed(self) -> None:
        """Rebuild the menu. A paged subclass can also reset its page index."""
        self._selectedItem = None
        self.menuRecycle = True

    globalTitle: Any = None
    """Globální titulní kontext společný pro všechny c_menu instance.

    Podporuje stejné vstupy jako c_menu_block_items nebo callable bez parametrů,
    který je vrátí. Hodnota se čte při každém překreslení, takže aplikace může
    zobrazovat například identitu aktuálního hostu ve všech podmenu.
    """

    showGlobalTitle: bool = True
    """Pokud False, globální titulní kontext se pro tuto instanci nezobrazí."""

    processingText: str = TXT_PROCESSING_CHOICE
    """Výchozí okamžitá odezva před spuštěním callable menu akce.

    Konkrétní c_menu_item ji může přepsat přes processingText; prázdný string
    odezvu vypne. Submenu navigace ji nevypisuje, protože změna obrazovky je
    sama okamžitou odezvou.
    """

    menu: list[c_menu_item] = []
    """ Položky menu mohou být: 
        - c_menu_item = normální položka menu
            - pokud callable funkce neobsahuje funkci ale class `c_menu` nebo jeho child, tak se předá kontrola tomuto menu
                a sem se vrací při esc nebo jeho ukončení 
            - pokud vrátí callable funkce v c_menui_item hodnotu
                - False tak nic nestane, čeká se na další klávesu
                - None tak se také nic nestane ale menu se překreslí a resetuje 
                - onSelReturn - následně se menu chová podle nastavení tohto objektu, ukončení, hlačení chyb atp
        - None = prázdný řádek
        - c_menu_title_label = nadpis sekce menu
    """

    title: c_menu_block_items = c_menu_block_items('Menu')
    """ Text 'Menu', může být jednořádkový nebo víceřádkový s LF bez CR
    Podporován je i List položek pro fomátování levého a pravého textu
    například:
        ```
        title=c_menu_block_items()
        title.append( ("Nadpis menu","c") ) # vycentrovaný nadpis zajístí 'c' v druhém parametru
        title.append( ("Verze:", "1.0.0") ) # levý a pravý text
        title.append( "-" ) # oddělovací čára kde musá být právě jeden znak z podporovaných znaků jako '-','*','+','_','=','~','.'
        title.append( ("Aktuální cesta:", os.getcwd()) )
        ```
    """

    subTitle: c_menu_block_items = c_menu_block_items()
    """ Podtitulek menu - je to řádek za title odsazený mezerou, může být multiline s LF bez CR """

    afterTitle: str = ""
    """ Text, který se zobrazí po menu tzn za oddělovací čarou """

    afterMenu: str = ""
    """ Text, který se zobrazí po menu tzn za oddělovací čarou voleb - pod menu """

    lastReturn: onSelReturn = None
    """ Poslední návratová hodnota z funkce onSelect """
    
    onEnterMenu: Callable[[], Union[onSelReturn, str, bool, None]] = None
    """ Funkce, která se zavolá před zobrazením menu, a dokáže menu bez zobrazení ukončit, lze použít pro tzv precheck.  
    Tzn je voláno jen jednou při před prvním zobrazení.
    - v `self._runSelItem` jsou data položky menu `c_menu_item`, která byla vybrána a vstoupila do `run`
    - v `self._mData` je reference na data c_menu_item z `_runSelItem`
    
    POZOR pokud vrátí neprázdný string tak se tím oznamuje aby bylo menu ukončeno s chybou, tzn vrátí se do předchozího
    kam předá tento text jako chybu
    
    Parameters:
        self (c_menu):  instance třídy `c_menu`, doporučuje se funkce z vlastního menu
        
    Returns:
        ret (onSelReturn): tak se návrat z měnu řídí touto proměnnou, POZOR property
            - `err` jen nastaví chybovou zprávu pod menu, neukončí jej
            - `ok`  jen zobrazí hlášku pod menu jako info
            - `endMenu` = True menu ukončí, pokud nastavíme `err` tak se zobrazí chyba `ok` je ignorováno
        ret (str):   pokud není prázdný tak se vrátí do předchozího menu s chybou
        ret (False): jen ukončí menu
        ret (None):  nebo cokoliv jiného nic neovlivní a pokračuje se dál
    """
        
    onShowMenu: Callable[[], None] = None
    """Sestavení záhlaví a položek před vykreslením při menuRecycle=True.
    Volá se při vstupu, F5 a po akci/podmenu, ne při pouhém pohybu výběru.
    Přepisuj metodou onShowMenu(self); navázaná metoda nemá další argumenty.
    
    Parameters:
        self (c_menu): instance třídy `c_menu`, doporučuje se funkce z vlastního menu
        
    Returns:
        None
    """
    
    onShownMenu: Callable[[], None] = None
    """Hook při menuRecycle po sestavení rámce, ještě před odesláním na stdout.
    Nevolá se při pouhém překreslení šipkami. Viz úplný lifecycle v c_menu.md.
    
    Parameters:
        self (c_menu): instance třídy `c_menu`, doporučuje se funkce z vlastního menu
        
    Returns:
        None
    """
    
    onExitMenu: Callable[[], Union[None, str, bool]] = None
    """ Funkce, která se zavolá po ukončení menu, např volba Back, ne pro Exit  
    
    Parameters:
        self (c_menu): instance třídy `c_menu`, doporučuje se funkce z vlastního menu
        
    Returns:
        ret (False): jen se menu neukončí - Zákaz ukončení menu
        ret (str):   pokud není prázdný tak se vrátí do předchozího menu s chybou
        ret (other): nic neovlivní a pokračuje se v ukončení menu
    """

    choiceBack: c_menu_item = c_menu_item( text_color(TXT_BACK,color=en_color.BRIGHT_BLACK), "b", lambda i: onSelReturn(endMenu=True), "")
    """ Položka menu pro návrat z menu, pokud nechceme zobrazit nastavíme na None """

    ESC_is_quit:bool=True
    """ Pokud je True, tak stisk ESC ukončí menu, pokud je False, tak se ignoruje
    Pokud je true tak se zobrazí v menu 'ESC - Exit' a b -Back ne
    """
    
    minMenuWidth:int=0
    """Minimální šířka menu, pokud je nastaveno tak se menu nezmenší pod tuto hodnotu"""

    choiceQuit: c_menu_item = c_menu_item( text_color(TXT_QUIT,color=en_color.BRIGHT_BLACK), "q", lambda i: exit(0), "")
    """ Položka menu pro ukončení programu, pokud nechceme zobrazit nastavíme na None """

    setInputMessageWitthToLastCalc:bool=True
    """Pokud je True, tak v modulu input nastaví min šířku zpráv podle poslední vypočítané šířky menu
    """

    _runSelItem:c_menu_item=None
    """ Položka menu, která byla vybrána a vstoupila do run, pokud bylo toto menu definováno jako sub menu v onSelect """
    
    _mData:Any=None
    """ menu Data, která byla předána z _runSelItem.data, můžeme přepsat v potomkovi správným typem pro IDE """

    _lastCalcMenuWidth: int = 50
    """poslední spočítaná šírka menu"""
    
    _selectedItem: c_menu_item = None
    """ Aktuálně vybraná položka menu  - označená při zobrazení """

    __regKeys:dict={}
    """ registrované klávesy pro menu, klíč je string klávesy, hodnota je funkce bez parametrů, 
    která se má spustit při stisku této klávesy"""

    def __init__(
        self,
        menu: list[c_menu_item,None,c_menu_title_label] = [],
        minMenuWidth:int|None=None,
        esc_is_quit:bool=None, # pokud None tak se použije self.ESC_is_quit
        quitEnable:bool=True,
        title:Union[str,c_menu_block_items]='Menu',
        subTitle:Union[str,c_menu_block_items]='',
    ):
        """Inicializace menu
        
        Parameters:
            menu (list[c_menu_item]): default `[]`, nepovinné, položky menu
            minMenuWidth (int): default `0`, nepovinné, minimální šířka menu, pokud je nastaveno tak se menu nezmenší pod tuto hodnotu,  
                povolené hodnoty jsou 0, a pak rozsah 20-100  
                - pokud None tak se použije self.minMenuWidth
            
            
        Raises:
            ValueError: pokud není menu list nebo obsahuje jiné typy než c_menu_item            
        """
        # Key handlers are instance-bound; never share them between menus.
        self.__regKeys = dict(self.__regKeys) if isinstance(self.__regKeys, dict) else {}
        
        # kontrola items
        if not isinstance(menu, (list, tuple)):
            raise ValueError(TXT_CMENU_ERR06)
        for i in range(len(menu)):
            if menu[i] is None:
                continue
            if not isinstance(menu[i], (c_menu_item,c_menu_title_label)):
                raise ValueError(TXT_CMENU_ERR07)
        self.menu = menu
        
        if not minMenuWidth is None:
            if not isinstance(minMenuWidth,int):
                raise ValueError(TXT_CMENU_ERR08)
            if minMenuWidth<0:
                minMenuWidth=0
            if minMenuWidth>100:
                minMenuWidth=100
            if minMenuWidth>0 and minMenuWidth<20:
                minMenuWidth=20
            self.minMenuWidth=minMenuWidth
        
        if not isinstance(esc_is_quit,bool) and esc_is_quit is not None:
            raise ValueError(TXT_CMENU_ERR09)
        if not esc_is_quit is None:
            self.ESC_is_quit=esc_is_quit
        
        if not isinstance(quitEnable,bool):
            raise ValueError(TXT_CMENU_ERR10)
        if not quitEnable:
            self.choiceQuit=None
            
        if isinstance(title,str):
            title=c_menu_block_items(title)
        if not isinstance(title,c_menu_block_items):
            raise ValueError(TXT_CMENU_ERR11.format(co="title"))
        self.title=title
        
        
        if isinstance(subTitle,str):
            subTitle=c_menu_block_items(subTitle)
        if not isinstance(subTitle,c_menu_block_items):
            raise ValueError(TXT_CMENU_ERR11.format(co="subTitle"))
        self.subTitle=subTitle
        
        # init s možností override ze static redefinice v child
        self.title=self.title
        self.showGlobalTitle=self.showGlobalTitle
        self.afterTitle=self.afterTitle
        self.afterMenu=self.afterMenu
        self.lastReturn=self.lastReturn
        self.onEnterMenu=self.onEnterMenu
        self.onShowMenu=self.onShowMenu
        self.onShownMenu=self.onShownMenu
        self.onExitMenu=self.onExitMenu
        self.choiceBack=self.choiceBack
        self.choiceQuit=self.choiceQuit
        self.ESC_is_quit=self.ESC_is_quit
        self.minMenuWidth=self.minMenuWidth
        self.setInputMessageWitthToLastCalc=self.setInputMessageWitthToLastCalc
        self._runSelItem=self._runSelItem
        self._mData=self._mData
        self._lastCalcMenuWidth=self._lastCalcMenuWidth
        self._selectedItem=self._selectedItem
        

    def __getList(self) -> list[c_menu_item]:
        """ Vrací seznam položek menu s, pokud není None, back a quit """
        ret: list[c_menu_item] = []
        for item in self.menu:
            ret.append(item)
            
        e=[]
        if self.choiceBack and  not self.ESC_is_quit:
            e.append(self.choiceBack)
        if self.ESC_is_quit:
            e.append(c_menu_item(text_color(TXT_ESC_isExit,color=en_color.BRIGHT_BLACK)))
        if self.choiceQuit:
            e.append(self.choiceQuit)
            
        if e:
            ret.append(None)
            ret.extend(e)

        # volby převedeme na malá otrimovaná písmena, včetně int na string
        for item in ret:
            if item is None:
                continue
            item.choice = str(item.choice).lower().strip()
            if type(item.choice) == int:
                item.choice = str(item.choice)
        
        return ret
    
    def keyBind(self, key: str, func: Callable[[c_menu_item | None], onSelReturn | None]) -> None:
        """Naváže na klávesu funkci, která obdrží vybranou položku nebo None.
        
        Parameters:
            key (str): klávesa pro spuštění funkce
            func (Callable[[c_menu_item], onSelReturn|None]): funkce s parametrem aktuálně vybraného itemu c_menu_item  
                - funkce by měla pocházet z tohoto objektu aby měla přístup k jeho property
                - funkce vrací
                    - None pokud chceme zůstat v menu
                    - nebo onSelReturn pro řízení menu jako exit apod.
                - Pokud chceme po návratu refreshnout menu pomocí onShowMenu, tak musíme 
                    nastavit self.menuRecycle=True v této funkci před návratem            
        Raises:
            ValueError: pokud je formát klávesy nebo funkce neplatný
        """
        if not isinstance(key,str) or not key:
            raise ValueError(TXT_CMENU_REG_KEY_ERR04)
        if not callable(func):
            raise ValueError(TXT_CMENU_REG_KEY_ERR05)
        
        if key in self.__regKeys:
            log.warning(TXT_CMENU_REG_KEY_ERR01.format(key=key))
        
        if key in [item.choice for item in self.__getList() if item]:
            log.warning(TXT_CMENU_REG_KEY_ERR03.format(key=key))
        if key in ['','\n','\r','\t','\b','\x1b[A','\x1b[B','\x1b[15~','\x7f']:
            log.warning(TXT_CMENU_REG_KEY_ERR03.format(key=key))
        
        
        self.__regKeys[key]=func
    
    def keyUnbind(self, key:str):
        """Odebere registrovanou klávesu pro menu
        
        Parameters:
            key (str): klávesa pro odebrání
            
        Raises:
            ValueError: pokud je formát klávesy neplatný
        """
        if not isinstance(key,str) or not key:
            raise ValueError(TXT_CMENU_REG_KEY_ERR02.format(key=key))
        
        if key in self.__regKeys:
            del self.__regKeys[key]
    
    @staticmethod
    def sanitizeToStr(val)->str:
        """pokud je None tak vrátí prázdný řetězec, jinak vrátí string
        
        Parameters:
            val: hodnota ke zpracování
            
        Returns:
            str: výstupní hodnota
        """
        try:
            return "" if val is None else str(val)
        except:
            return ""
    
    @staticmethod
    def sanitizeListFroProcess(lst)->List[Tuple[str,str]]:
        """Převede list na list řetězců, pokud je None tak vrátí prázdný list
        
        Parameters:
            lst: list k zpracování
            
        Returns:
            List[List[str,str]]: výstupní list
        """
        if isinstance(lst,str):
            lst=[lst]
        if not isinstance(lst, (list, tuple)):
            raise ValueError(TXT_CMENU_ERR04)

        if not lst:
            return []
                
        return [
            [i, ""] if isinstance(i, str) else
            [c_menu.sanitizeToStr(i[0]), c_menu.sanitizeToStr(i[1])]    if isinstance(i, (tuple, list)) and len(i) > 1  else
            [c_menu.sanitizeToStr(i[0]), ""                        ]    if isinstance(i, (tuple, list)) and len(i) == 1 else
            [" "                       , ""                        ]    if isinstance(i, (tuple, list)) and len(i) == 0 else
            ["ERROR, row type"         , ""                        ]
            for i in lst
        ]
    
    @staticmethod
    def getBrackets(b:str|bool)->Tuple[str,str]:
        """Sanitizuje vstup a vrátí pár závorek podle zadaného znaku
        
        Parameters:
            b (str): závorka, může být "(","[","{","<" anebo "",  
                 pro nepárové znaky jsou povolené tyto znaky "/","\\","|"
                - pokud je b False tak se závorky nevykreslí tzn vrátí se prázdné řetězce
        
        Returns:
            Tuple[str,str]: pár závorek L a R
        """
        if b is False:
            return "",""
        
        # sanitizace závorek
        b = b[0] if isinstance(b, str) and b else "" 
        
        if not b:
            return "",""
                
        if ( x:=_bracket_pairs.get(b) ):
            return b, x
        elif b in [":","-"]:
            return b + " ", ""
        
        return "",""
    
    @staticmethod
    def ansi_center(s: str, width: int) -> str:
        """Center pro ANSI text (neničí barvy)."""
        real_len = len(text_remove_terminal_ASCII_ESC(s))
        if real_len >= width:
            return s
        
        total_pad = width - real_len
        left = total_pad // 2
        right = total_pad - left
        return (" " * left) + s + (" " * right)    
    @staticmethod
    def processList(
        lst: c_menu_block_items,
        onlyOneColumn: bool = False,
        spaceBetweenTexts: int = 3,
        rightTxBrackets: str|bool = "(", # podpora False=vypnuto - "", "(", "[", "{", ":" a "-"
        minWidth: int = 0,
        linePrefix:str='', # může být například '- '
        lineColor: Union[en_color, None] = None,
        lineInverse=False,
    )-> Tuple[List[str],int]: # list položek a max délku řádku        
        spaceBetweenTexts = constrain(spaceBetweenTexts, 3, 100)

        if not lst:
            return [], 0
        
        if not isinstance(lst, c_menu_block_items):
            raise ValueError(TXT_CMENU_ERR02)
        
        if lineColor is None and lst.blockColor is not None:
            lineColor = lst.blockColor
        
        if lst.blockInverse is True:
            lineInverse = True
                
        lst=lst()

        # nastavíme levou a pravou stranu závorek
        brL,brR=c_menu.getBrackets(rightTxBrackets)

        # Převedeme list na list řetězců
        ret = []
        for item in lst:                                    
            x1 = item[0].splitlines()
            x2 = item[1].splitlines() if len(item) > 1 else []
            
            i_l=[""] if not x1 else x1
            i_r=[""] if not x2 else x2
            center = (item[1] or "").strip().lower() == "c"
            
            if center:
                # pokud je požadováno centrování, tak nastavíme pravý text na prázdný a provedeme centrování
                max_len = max(len(text_remove_terminal_ASCII_ESC(line)) for line in i_l)
                max_len = max(max_len, minWidth)
                i_l = [ c_menu.ansi_center(line, max_len) for line in i_l ]
                i_r = [''] * len(i_l)
            else:
                # dorovnej délky polí
                if len(i_l) > len(i_r):
                    i_r.extend([""] * (len(i_l) - len(i_r)))
                elif len(i_r) > len(i_l):
                    i_l.extend([""] * (len(i_r) - len(i_l)))
                
            # zpracujeme přídavky            
            #   prefix
            i_l = [ f'{linePrefix}{i}' for i in i_l]
            #   závorky                    
            i_r = [ f"{brL}{i}{brR}" if i else '' for i in i_r]
                    
            # vyžadujeme jeden column tak pravý vynulujeme
            if onlyOneColumn:
                i_r = [''] * len(i_l)

            # toto by vážně nemělo nastat - pro jistotu
            if len(i_l) != len(i_r):
                raise ValueError(TXT_CMENU_ERR01)
            
            # přidáme do výsledku
            ret.extend(zip(i_l, i_r))
        lst=ret

        width=minWidth
        # vypočítáme maximální délku levého a pravého sloupce
        for i in ret:
            l=len(text_remove_terminal_ASCII_ESC(i[0]))
            r=len(text_remove_terminal_ASCII_ESC(i[1]))
            c= l+r
            if l>1 and r>0:
                c+=spaceBetweenTexts
            width = max(width, c)

        # vytvoříme list z width
        ret = []
        for i in lst:
            l=text_remove_terminal_ASCII_ESC(i[0])
            r=text_remove_terminal_ASCII_ESC(i[1])
            
            sp_btw = width - len(l)
            if len(l) > 0 and len(r) > 0:
                sp_btw = sp_btw - len(r)                
                        
            if sp_btw < 0:
                raise ValueError(TXT_CMENU_ERR03.format(tx=sp_btw))
            
            # generování řádku se str nebo tuple, výstup bude jen List[str] s konstantní šířkou
            if l and r:
                # oba sou texty tak append-neme s mezerou mezi
                ret.append(f"{i[0]}{' ' * sp_btw}{i[1]}")
            elif l and not r:
                # jen levý text
                # pokud se jedná o jednoznakový znak z `_lineCharList` tak se zopakuje v délce width
                spl=l.strip() # získáme čisté znaky
                splW=len(l)-len(spl) # zjistíme počet mezer na začátku
                if not spl and splW>0:
                    # pokud je to mezera nebo mezery tak spacer
                    ret.append( " " * width)
                else:
                    pref=spl.startswith("- ") # pokud je to prefix tak použijeme posléze
                    if pref and len(spl)==3:
                        spl=spl[2]
                        splW=0 # oddělovač se kreslí od začátku bez odrážky
                    # byly přítomné znaky, otestujeme zda je to znak z _lineCharList
                    if spl in _lineCharList and len(spl)==1:
                        # pokud je to znak z _lineCharList, tak se zopakuje width krát
                        # dosadíme mezery na začátek pokud byly
                        ret.append( " " * splW + (width-splW) * spl )
                    else: # jinak se dorovná mezerami zprava
                        ret.append(i[0]+(" " * (width-len(l))))                                        
            else:
                # jen pravý text
                # dorovnáme mezerami zleva
                ret.append( (" " * (width-len(r))) + i[1])
                         
        if lineColor is not None:
            ret = [ text_color(line, lineColor) for line in ret ]
        if lineInverse:
            ret = [ text_inverse(line) for line in ret ]
        return ret, width

    @staticmethod
    def printBlok(
        title_items: Union[c_menu_block_items,List[str], List[Tuple[str, str]], List[List[str]]],
        subTitle_items: Union[c_menu_block_items,List[str], List[Tuple[str, str]], List[List[str]]],
        charObal: str = "*",
        leftRightLength: int = 3,
        charSubtitle: str = "-",
        eof: bool = True,
        space_between_texts: int = 3,
        min_width: int = 0,
        rightTxBrackets: str = "(",
        outToList:list=None,
        lineColor: Union[en_color, None] = None,
    ) -> int:
        """
        Vytiskne blok textu s ohraničením nebo bez, podle volby
        
        Parameters:
            title_items (Union[c_menu_block_items,List[str], List[Tuple[str, str]], List[List[str]]]): Položky k vytisknutí, může být:
                - `c_menu_block_items` identický s `List[Tuple[str, str]]`
                - `str`, tak se vytiskne zleva doprava
                - `tuple`, tak se vytiskne index 0 zleva doprava a index 1 zprava doleva
                - `list` = stejně jako tuple
            subTitle_items (Union[c_menu_block_items,List[str], List[Tuple[str, str]], List[List[str]]]): Položky podtitulku, může být:
                (platí stejné typy jako pro `title_items`),  
                které budou odsazené `charSubtitle` pokud je uveden; pokud je prázdný řetězec `""`,
                mají stejné zarovnání jako `title_items`
            charObal (str): Znak ohraničení:  
                - pokud je prázdný řetězec `""`, ohraničení se nezobrazí
                - Pokud se jako znak ohraničení použije `'|'`, vytiskne se horní a dolní řádek znakem `'-'`, pouze tam kde je text mezi ohraničeními.
            leftRightLength (int): Počet znaků charObal na levé a pravé straně, pokud nula tak je vynechán
                min 0 max 10
            charSubtitle (str): Znak odsazení pro podtitulek, může být "" jinak se použije jako prefix + mezera
            eof (bool): True pokud se má přidat prázdný řádek na konec
            space_between_texts (int): Počet mezer mezi levým a pravým textem u tuple položek, výchozí je 3
            min_width (int): Minimální šířka menu
            rightTxBrackets (str): default = "(" typ závorky nebo odsazení, pokud:  
                - "(","[","{" tak se zobrazí závorky kolem pravého textu tzn např "xxx" bude "(xxx)
                - "" tak se text neupravuje
                - ":","-" tak budou použity jako odsazení, tzn např "xxx" bude ": xxx"
                - POZOR pokud nastavíme rightBrackets v c_menu_block_items tak má přednost před tímto nastavením
            outToList (list): Pokud je uveden, tak se výstup vytiskne/přidá do tohoto listu místo na obrazovku
            
        Returns:
            int: délka nejdelšího řádku, vnější rozměr
        
        """
        title_items = c_menu_block_items(title_items)
        subTitle_items = c_menu_block_items(subTitle_items)
        
        if not isinstance(lineColor, (en_color, type(None))):
            raise ValueError("Invalid format of lineColor")
        
        # Sanitizace vstupů
        charObal = charObal[0] if isinstance(charObal, str) and charObal else ""
        leftRightLength = constrain(leftRightLength,0,10) if isinstance(leftRightLength, int) else 0
        
        # Zajištění, že pokud je leftRightLength 0 nebo charObal prázdný, obalování nebude použito
        if leftRightLength == 0 or not charObal:
            leftRightLength = 0
            charObal = ""        
        
        # Určení, jestli bude použito ohraničení, tady už je jedno jesli or nebo and
        obal = bool(charObal or leftRightLength)
        
        # Určení šířky ohraničení
        obalW = leftRightLength * 2 + 2 if obal else 0        
        
        # init var    
        width = max(0, min_width - obalW)
        out=[]
        
        # jen zjistíme šířku tutilků, pokud by byly náhodou delší jak title items
        width = max(width, 
            c_menu.processList(
                subTitle_items,
                onlyOneColumn=False,
                linePrefix=charSubtitle+" ",
                minWidth=width,
                rightTxBrackets=subTitle_items.rightBrackets if subTitle_items.rightBrackets is not None else rightTxBrackets,
                lineColor=lineColor
            )[1]
        )
        pass
        # začínáme finální výpočty, tzn první title ale už s min_width titulků
        processed_title_items = c_menu.processList(
            title_items,
            onlyOneColumn=False,
            spaceBetweenTexts=space_between_texts,
            minWidth=width,
            rightTxBrackets=title_items.rightBrackets if title_items.rightBrackets is not None else rightTxBrackets,
            lineColor=lineColor
        )
        width = max(width, processed_title_items[1])
        processed_title_items = processed_title_items[0]

        # finálně zpracujeme subTitle_items, protože se mohla změnit šířka o title items
        processed_subTitle_items = c_menu.processList(
            subTitle_items,
            onlyOneColumn=False,
            linePrefix=charSubtitle+" ",
            minWidth=width,
            rightTxBrackets=rightTxBrackets,
            lineColor=lineColor
        )
        width = max(width, processed_subTitle_items[1])
        processed_subTitle_items = processed_subTitle_items[0]

        # finální komplet items
        menu = processed_title_items + processed_subTitle_items      
        
        # vytvoříme spacer z charObal, pokud je "" tak bude ""
        # pokud roura tak změníme na mínus
        ow=width + ( 2 if obal else 0 )
        spacer = "-" * ow if charObal=="|" else charObal * ow
                
        h_Obal = charObal * leftRightLength

        if obal:
            # přidáme okraje na spacer, pokud je obal
            # spacer by měl být = width+obalW
            spacer = f"{h_Obal}{spacer}{h_Obal}"
        
        if obal:
            # vložíme horní ohraničení, pokud je požadováno
            out.append(spacer)
        
        # vložíme položky menu podle obalu
        out.extend(
            [
                f"{h_Obal} {item} {h_Obal}" if obal else item
                for item in menu
            ]
        )
                            
        if obal:            
            # Vytiskneme spodní ohraničení, pokud je požadováno
            out.append(spacer)
        
        if eof:
            # Přidáme prázdný řádek, pokud je eof nastaveno na True
            out.append("")

        if isinstance(outToList,list):
            # nechceme tisknout ale vrátit
            outToList.extend(out)
        else:
            # požadujeme tisk, nechceme vracet
            print("\n".join(out))
        
        return max(width, width+obalW)

    def _print_getMenuList(self,menu_list:List[c_menu_item],width:int)->list:
        """interní funkce, vrátí list pro  tisk menu položek

        Parameters:
            menu_list (list): seznam položek menu z funkce __getList
            width (int): šířka menu

        Returns:
            list: list of tuples pro tisk menu, tzn pro vstup do printBlok
        """
        # zjistíme maximální délku choice
        max_l_LenChoices=0
        for item in menu_list:
            if not item.hidden and item.enabled and item.choice:
                max_l_LenChoices=max(max_l_LenChoices,len(item.choice))
        # vytvoříme menu
        ch=[]
        for item in menu_list:
            if not item.hidden:
                lbl=item.label
                # Unavailable actions and informational rows have no visible
                # shortcut. Their actual application state belongs in label/atRight.
                choice = item.choice if item.enabled else ""
                chcs = choice.ljust(max_l_LenChoices)
                chcs += " - " if choice else "   "
                if len(str(lbl).strip())==0:
                    chcs = ""
                    lbl = ""
                elif lbl in _lineCharList:
                    chcs = ""
                    # lbl = lbl * (width-5) # -2 mezery uvnitř obalu
                    
                sel="  "
                if item.enabled and item.choice and self._selectedItem==item:
                    sel=chr(0x25B6)+" " # černá šipka doprava
                
                ch.append( [f"{sel}{chcs}{lbl}",item.atRight] )
        return ch
        

    def __print(self, lastRet: onSelReturn = None, toOut:list=None) -> int:        
        afterTitle=self.afterTitle
        if isinstance(afterTitle,str):            
            afterTitle=afterTitle.splitlines()
        afterTitle=c_menu_block_items(afterTitle)
        
        afterMenu=self.afterMenu
        if isinstance(afterMenu,str):
            afterMenu=afterMenu.splitlines()
        afterMenu=c_menu_block_items(afterMenu)
            
        # vygenerujeme menu položky voleb
        mx = self.__getList()
        x=self.checkItemChoice(mx)
        if x:
            raise ValueError(TXT_RPT_CHCS+": "+', '.join(x))
        
        menu_list=[]
        for item in mx:
            if isinstance(item, c_menu_title_label):
                menu_list.extend([
                    c_menu_item(''),
                    item,
                    c_menu_item('')
                ])
            elif item is None:
                menu_list.append(c_menu_item(''))
            else:
                menu_list.append(item)
        
        tt=self.title
        if isinstance(tt,str):
            tt=tt.splitlines()
        tt=c_menu_block_items(tt)

        if self.showGlobalTitle and c_menu.globalTitle is not None:
            global_title = c_menu.globalTitle
            if callable(global_title):
                global_title = global_title()
            if isinstance(global_title, str):
                global_title = c_menu_block_items(global_title)
            elif not isinstance(global_title, c_menu_block_items):
                global_title = c_menu_block_items(global_title)
            if global_title:
                tt = c_menu_block_items(
                    [*global_title(), *tt()],
                    rightBrackets=tt.rightBrackets,
                    blockColor=tt.blockColor,
                    blockInverse=tt.blockInverse,
                )

        st=self.subTitle
        if isinstance(st,str):
            st=st.splitlines()
        st=c_menu_block_items(st)        
        
        out=[]
        width=self.minMenuWidth
        # dva průchody, výpočetní a zobrazení
        for step in range(2):        
            out=[]
                  
            # záhlaví menu  
            width = max(width, self.printBlok(tt, st, "|", 3, "-", True, min_width=width, outToList=out) )

            # pokud je tak afrerTitle
            if self.afterTitle:
                width = max(width, self.printBlok(afterTitle, [], "", 0, "", False, min_width=width, outToList=out))

            ch=self._print_getMenuList(menu_list,width)            
            width = max(width,self.printBlok(ch, [], "-", 0, "", True,min_width=width, outToList=out))
                        
            if self.afterMenu:
                width = max(width, self.printBlok(afterMenu, [], "", 0, "", False, min_width=width, outToList=out))
                
            if lastRet and isinstance(lastRet, onSelReturn):
                if lastRet.err:
                    width = max(width, self.printBlok([TXT_ERR, lastRet.err], [], "!", 3, "", False,min_width=width , outToList=out, lineColor=en_color.BRIGHT_RED))
                if lastRet.ok:
                    width = max(width, self.printBlok([TXT_NFO, lastRet.ok], [], "-", 3, "", False,min_width=width, outToList=out, lineColor=en_color.BRIGHT_GREEN))
        
        # inverze přes escape pokud >
        for i in range(len(out)):
            if out[i].startswith(" "+chr(0x25B6)) or out[i].startswith(chr(0x25B6)):
                out[i]=text_inverse(out[i])
             
        if isinstance(toOut,list):
            toOut.extend(out)
        else:
            cls(False)
            print("\n".join(out),flush=True)

        return width

    def searchItem(self, choice: str) -> Tuple[c_menu_item, bool]:
        """ Vyhledá položku menu podle klávesy/zkratky vrací:
        - None = Nenalezeno
        - c_menu_item = nalezeno
        - True = volba byla nalezena částečně, např pro víceznakové položky, tzn choice
          je částí textu od počátku v item.choice
        """
        if not choice:
            return None, False
        c=str(choice).lower().strip()
        choice=None
        partOfLonger=False
        for item in self.__getList():
            if not item is None and  item.enabled and not item.hidden and item.choice:
                if item.choice == c:
                    if choice is None:
                        choice = item
                if item.choice.startswith(c) and len(c) != len(item.choice):
                    partOfLonger=True
        return  choice, partOfLonger        
    
    def nextItem(self, forward:bool=True) -> None:
        """Posun na další položku menu

        Parameters:
            forward (bool, optional): True = další, False = předchozí. Defaults to True.
            
        Returns:
            None
        """
        ls = self.__getList()
        if not ls:
            self._selectedItem = None
            return

        max_count = len(ls)
        if self._selectedItem is None:
            pos = 0
        else:
            try:
                pos = (ls.index(self._selectedItem) + (1 if forward else -1)) % len(ls)
            except ValueError:
                pos = 0

        while max_count > 0:
            x = ls[pos]
            if not x is None and x.enabled and not x.hidden and x.choice:
                self._selectedItem = x
                return
            pos = (pos + (1 if forward else -1)) % len(ls)
            max_count -= 1

        self._selectedItem = None           

    def checkItemChoice(self, list:list[c_menu_item]) -> Union[None, List[str]]:
        """ Zkontroluje zda se neopakuje klávesová zkratka v menu a vrací
        - None pokud je vše v pořádku
        - list[str] seznam položek, které mají stejnou klávesu        
        """
        ch=[]
        err=[]
        for i in list:
            if i is None:
                continue
            if not i.hidden and i.enabled and i.choice:
                if i.choice in ch:
                    err.append(TXT_RPT_CHCS+': '+i.choice)
                ch.append(i.choice)
        return err if len(err)>0 else None
        
    def run_refresh(self,c:str,first:bool=False) -> Union[bool,str]:
        """pokud vrátí string tak se menu ukončí s chybou a vrátí tento string jako chybu"""
        from .input import setMinMessageWidth
        if first:
            sys.stdout.write(
                f"\033[H{TXT_SCR_LDNG}\033[J"
            )
        
        err=[]                 
        if self.menuRecycle:
            if self.onShowMenu:
                try:
                    # log.debug(f"onShowMenu")
                    self.onShowMenu()
                except Exception as e:
                    self.lastReturn = onSelReturn(err=str(e))
                    log.error(f"Exception on onShowMenu",exc_info=True)
                    err.append(
                        f" Exception on onShowMenu: {str(e)}, file: {traceback.extract_tb(e.__traceback__)[-1].filename}, line: {traceback.extract_tb(e.__traceback__)[-1].lineno}"
                    ) 
        
        if self._selectedItem is None:
            self.nextItem()
        out=[]
        self._lastCalcMenuWidth = self.__print(self.lastReturn, out)
        if self.setInputMessageWitthToLastCalc is True:
            setMinMessageWidth(self._lastCalcMenuWidth)
        
        if self.menuRecycle:
            if self.onShownMenu:
                try:
                    # log.debug(f"onShownMenu")
                    self.onShownMenu()
                except Exception as e:
                    self.lastReturn = onSelReturn(err=str(e))
                    log.error(f" Exception on onShownMenu",exc_info=True)
                    err.append(str(e))
        
        if not c:
            out.append(TXT_PRESS_KEY)
        if len(c) > 0:            
            ci=text_inverse(f" {c} ")
            out.append(TXT_SEL_INFO.format(c=ci))
        else:
            out.append(TXT_SELECT.format(c=c))
            
        ok=True
        if len(err)>0:
            out.extend(err)
            ok=False
        
        # \033[H - nastaví kurzor na začátek obrazovky
        # \033[J - smaže od kurzoru dolů
        # \033[K - smaže řádek od kurzoru doprava
        o="\033[K"+("\n\033[K".join(out))+"\n"
        sys.stdout.write(
            f"\033[H{o}\033[J"
        )
        # Ensure the fully rendered frame reaches TTY/PTY frontends before
        # getKey() enters its blocking read. Some wrappers do not line-buffer
        # ANSI cursor-control output reliably.
        sys.stdout.flush()

        return ok

    menuRecycle:bool=False

    idleExitSafe: bool = False
    """Explicitly permits idle exit with no draft or result to preserve.

    Defaults to protected. An editor may override this with a property that is
    True only while its draft matches the saved state. A safe state must also
    make its exit hook noninteractive. Do not opt in menus
    whose caller needs a result or performs work after a child returns.
    """

    idleExitCheck: Callable[[MenuIdleState], bool] | None = None
    """Root-owned policy, called once per second only while waiting for a key.

    True requests a normal unwind of this menu session, only when every menu
    on the stack is safe_to_close. No checks run during callbacks or prompts.
    Nested menus inherit the root policy. None preserves blocking input.
    """

    onRefresh: Callable[[], onSelReturn | None] | None = None
    """Optional explicit F5 data refresh; ordinary repaint/navigation never calls it."""

    def _read_menu_key(self) -> str | bool | None:
        session = _idle_session.get()
        if session is None or session.check is None:
            return getKey(ESC_isExit=True)
        started = monotonic()
        while True:
            key = getKey(ESC_isExit=True, timeout=1.0)
            if key is not None:
                return key
            state = MenuIdleState(tuple(session.menus), monotonic() - started)
            try:
                close = session.check(state)
                safe = state.safe_to_close
            except Exception:
                log.exception("Idle exit policy failed; keeping the menu open")
                continue
            if close is True and safe:
                raise _MenuIdleExit()

    def run(self, item: c_menu_item | None = None) -> str | None:
        """Run this menu and restore session context on every exit path.

        Idle exit unwinds through finally blocks to this session's root.
        Protected menus and callbacks are never interrupted by the policy.
        """
        session = _idle_session.get()
        root = session is None
        token = None
        if session is None:
            session = _MenuIdleSession(self.idleExitCheck)
            token = _idle_session.set(session)
        session.menus.append(self)
        resume = False
        try:
            while True:
                try:
                    return self.__run(item, resume=resume)
                except _MenuIdleExit:
                    if not self._finish_idle_exit(item):
                        resume = True
                        self._selectedItem = None
                        continue
                    if not root:
                        raise
                    log.info("Menu session ended at an explicitly safe idle point")
                    return None
        finally:
            session.menus.pop()
            if token is not None:
                _idle_session.reset(token)

    def _finish_idle_exit(self, item: c_menu_item | None) -> bool:
        try:
            if self.idleExitSafe is not True:
                return False
        except Exception:
            log.exception("Idle safety state failed; keeping the menu open")
            return False
        result = self.callExitMenu(item, idle=True)
        if isinstance(result, str) and result:
            self.lastReturn = onSelReturn(err=result)
            return False
        return result is not False

    def __run(self, item: c_menu_item | None = None, *, resume: bool = False) -> str | None:
        """ Spustí menu 
        pokud se spouští z parent menu tak 'item' obsahuje položku menu, která byla vybrána,
        tato položka je zapsána do self._runSelItem a může být použita v rámci tohoto objektu menu, navíc data z této položky
        jsou zapsána do self._mData a stejně tak mohou být použita v rámci tohoto objektu menu
        
        pokud je to volání menu<>menu a vrátí string, tak se string přenese jako chyba do parent menu a zobrazí
        
        Po návratu z menu:
            - (bez chyby) lze poslední vybranou položku získat z metodou **getLastSelItem**
            - šířku lze získat metodou **getCalcWidth**
        
        Parameters:
            item (c_menu_item, optional): Položka menu, která byla vybrána. Defaults to None.
            
        Returns:
            Union[None,str]: None pokud je vše v pořádku, jinak string s chybou
        
        """
        if not resume:
            self._runSelItem=item
            self._mData=None
            if self._runSelItem:
                if hasattr(self._runSelItem,'data'):
                    self._mData=self._runSelItem.data
        
        first = True
        """První načtení menu a s tímspojené akce jako text loadnig nebo první zpoždění kvůli klávesnici"""
        
        log.info(f" >>> RUN Menu '{self.__class__.__name__}' started ---")
        c=""
        
        self.selectedItem = None
        self.menuRecycle=True
        
        if not resume and self.onEnterMenu:
            try:
                x=self.onEnterMenu()
                if x is False:
                    return None
                elif isinstance(x,str):
                    return x
                if isinstance(x, onSelReturn):
                    if x.endMenu:
                        return x.err if x.err else None
                    self.lastReturn=x
            except Exception as e:
                log.error(f"Exception on onEnterMenu",exc_info=True)
                return "Exception on onEnterMenu: "+str(e)
        
        while True: 
            x=self.run_refresh(c,first)
            self.menuRecycle=False
            if isinstance(x,str):                
                return x
            
            if first:
                sleep(0.25) # opoždění při prvním načtení aby se stihla klávesnice stabilizovat a nezopakovala se např volba
            first = False

            try:
                xc=self._read_menu_key()
            except KeyboardInterrupt:
                # Ctrl+C zachytáváme pouze při bezpečném čekání na vstup.
                # KeyboardInterrupt z běžící onSelect akce se sem nedostane a
                # může tak zachovat její vlastní cleanup/finally chování.
                log.info("KeyboardInterrupt while waiting for menu input")
                self._selectedItem=None
                c=""
                e=self.callExitMenu(item)
                if isinstance(e,str):
                    return e
                if e is False:
                    self.menuRecycle=True
                    first=True
                    continue
                return

            # pokud je klávesa string tak vezmeme první znak do xk pro jednoznakové testy
            xk=''
            if isinstance(xc,str) and xc:
                xk=xc[0]
            
            self.lastReturn = None
            # zpracuje escape
            if xc is False:
                if c:
                    # pokud je zadána sekvence kláves tak se napřed zruší než se provede escape menu, pokud je povoleno
                    c=""
                    continue # čekej na další klávesu
                if self.ESC_is_quit:
                    # je povoleno exit
                    e=self.callExitMenu(item)
                    if isinstance(e,str):
                        # chybu předáme
                        self._selectedItem=None # zrušíme výběr je to EXIT
                        return e
                    if e is not False:
                        # návrat bez chyby a zákazu
                        self._selectedItem=None # zrušíme výběr je to EXIT
                        return                
                continue # Nebyla detekována akce ESC nebo byl detekován zákaz (False) - čekej na další klávesu
            # F5 - refresh
            elif xc == '\x1b[15~':
                if self.onRefresh is not None:
                    try:
                        refreshed = self.onRefresh()
                        if isinstance(refreshed, onSelReturn):
                            self.lastReturn = refreshed
                    except Exception as error:
                        self.lastReturn = onSelReturn(err=str(error))
                        log.error('Exception during explicit refresh', exc_info=True)
                self.menuRecycle=True
                continue
            elif xc == '\x7f':
                ## pokud backspace tak vymažeme poslední znak
                c=c[:-1]
                continue # čekej na další klávesu
            #elif xc in ['\x1b[A','\x1b[B','\x1b[C','\x1b[D']:
            elif xc in ['\x1b[A','\x1b[B']:
                # detekovány klávesy šipek, tak zpracuj
                if xc == '\x1b[A':
                    self.nextItem(False)
                elif xc == '\x1b[B':
                    self.nextItem(True)
                continue # čekej na další klávesu
            elif xk in ['\t',' ']:
                # zakázané znaky
                continue
            # projdeme regKey mapu
            elif xc in self.__regKeys:
                fn=self.__regKeys[xc]
                try:
                    if callable(fn):
                        log.debug(f"regKeyMap '{xk}' called")
                        e=fn(self._selectedItem)
                        if isinstance(e,onSelReturn):
                            self.lastReturn=e
                        first=True # po návratu je to vpodstatě také první načtení menu
                        if e is None:
                            continue # čekej na další klávesu
                        
                        if e.endMenu:
                            e=self.callExitMenu(item)
                            if isinstance(e,str):
                                return e
                            if e is not False:
                                return
                            
                    else:
                        log.warning(f"regKeyMap '{xk}' is not callable")
                except Exception as e:
                    self.lastReturn = onSelReturn(err=f'Exception:\n'+traceback.format_exc())
                    log.error(f" Exception on regKeyMap '{xk}'",exc_info=True)
                continue # čekej na další klávesu
            
            # Registered special keys were dispatched above. Ignore any
            # remaining escape token (including incomplete sequences) rather
            # than treating its ESC prefix as a shortcut and clearing selection.
            if not xk or xc.startswith("\x1b"):
                continue

            if not xk in ['\r','\n']:
                # pokud není RETURN tak přidej znak a vymaž old položku 
                # a najde položku k aktuální volbě
                c+=xk
                self._selectedItem=None
            
                # najdeme novou položku pokud nebyl enter
                s_chr_itm=self.searchItem(c)
                if s_chr_itm[0]:
                    # nalezena položka z hodná s aktuální volbou, tj znakem nebo sadou znaků
                    # toto musí být před testem delší volby, která má continue a pak by se nezapsala do self
                    self._selectedItem = s_chr_itm[0]
                if s_chr_itm[1] is True:
                    # byla nalezená položka ale její volba je obsažena v jiné delší volbě, tak se pokračuje čekáním na další znak
                    continue                
                if self._selectedItem:
                    c=""
                    continue
                c=""
            
            # zpracuj RETURN key
            if not self._selectedItem:
                # pokud RETURN klávesa a není nic vybráno tak další key
                continue
            
            # je vybráno tak zpracujeme
            item=self._selectedItem
            try:
                if isinstance(item.onSelect,c_menu):
                    # detekováno submenu, zpracuj
                    cls()
                    log.debug(f"Sub menu '{item.label}' started ---")
                    m:c_menu = item.onSelect
                    m.minMenuWidth = max(m.minMenuWidth,self._lastCalcMenuWidth)
                    e=m.run(item)
                    first=True # po návratu je to vpodstatě také první načtení menu
                    # zpracuj návratovou hodnotu ze submenu
                    if isinstance(e,str):
                        self.lastReturn = onSelReturn(err=e)
                    else:
                        self.lastReturn = onSelReturn()
                else:
                    # volej funkci onSelect
                    log.debug(f"onSelect '{item.label}'")
                    if isinstance(item, c_menu_item) and item.clearScreenOnSelect is True:
                        cls()
                    processing_text = self.processingText if item.processingText is None else item.processingText
                    print_processing_status(processing_text, item.label)
                    self.lastReturn = item.onSelect(item)
                    if self.lastReturn is False:
                        self.lastReturn = onSelReturn()
                        continue # čekej na další klávesu
                    
                    # zpracuj návratovou hodnotu z funkce onSelect
                    first=True # po návratu je to vpodstatě také první načtení menu
                    if not isinstance(self.lastReturn, onSelReturn):
                        if isinstance(self.lastReturn, str):
                            ## pokud začíná 'OK' tak není chyba ale info
                            if self.lastReturn[:2].upper() == 'OK':
                                self.lastReturn = onSelReturn(ok=self.lastReturn)
                            else:
                                self.lastReturn = onSelReturn(err=self.lastReturn)
                        else:
                            self.lastReturn = onSelReturn()                            
            except Exception as e:
                self.lastReturn = onSelReturn(err=f'Exception:\n'+traceback.format_exc())
                log.error(f" Exception on processing choice",exc_info=True)
            finally:
                self.menuRecycle=True
                pass
                
            if item.onAfterSelect:
                try:
                    item.onAfterSelect(self.lastReturn,item)
                except Exception as e:
                    self.lastReturn.err = str(e)
                    log.error(f" Exception on onAfterSelect",exc_info=True)
            
            if self.lastReturn.endMenu:
                e=self.callExitMenu(item)
                if isinstance(e,str):
                    return e
                if e is not False:
                    return
            
            self._selectedItem = None
            sleep(0.1) # malá pauza než se znovu vykreslí menu
       
    def getLastSelItem(self) -> Union[None,c_menu_item]:
        """Vrátí poslední vybranou položku menu
        
        Parameters:
            None
            
        Returns:
            Union[None,c_menu_item]: None pokud není vybrána žádná položka, jinak c_menu_item
        """
        if isinstance(self._selectedItem,c_menu_item):
            return self._selectedItem
        return None
    
    def getCalcWidth(self) -> int:
        """Vrátí šířku menu po posledním zobrazení
        
        Parameters:
            None
            
        Returns:
            int: šířka menu
        """
        return self._lastCalcMenuWidth
                
    def callExitMenu(self, itm: c_menu_item | None, *, idle: bool = False) -> bool | str | None:
        """Interní funkce  
        Zavolá funkci onExitMenu a zpracuje návratovou hodnotu
        
        Parameters:
            itm: položka menu, která byla vybrána
            idle: při automatickém odchodu musí výjimka konec zakázat
            
        Returns:
            Union[bool,str,None]: návrat je:
                - **False** pokud se nemá ukončit menu
                - **string** s chybou pokud se má ukončit s chybou,
                - **None** pokud se má ukončit bez chyby
        """
        cls()
        if self.onExitMenu:
            try:
                x=self.onExitMenu()
                if x is False:
                    self.lastReturn = onSelReturn(err=TXT_ABORTED)
                    return False
                if isinstance(x,str):
                    return x
                return None
            except Exception as e:
                self.lastReturn = onSelReturn(err=str(e))
                log.error(f" Exception on onExitMenu",exc_info=True)
                if idle:
                    return False
        log.info(f" <<< Menu END ---")
        return None
    
    def __repr__(self):
        r= (
            f"c_menu( '{self.title}'"
                f", '{self.subTitle}'"
                f", '{self.afterTitle}'"
                f", '{self.afterMenu}'"
            ")"
        )
        return r

def printBlock(
    
    title_items: Union[c_menu_block_items, List[str], List[Tuple[str, str]], List[List[str]]],
    subTitle_items: Union[c_menu_block_items, List[str], List[Tuple[str, str]], List[List[str]]],
    charObal: str = "*",
    leftRightLength: int = 3,
    charSubtitle: str = "-",
    eof: bool = True,
    space_between_texts: int = 3,
    min_width: int = 0,
    rightTxBrackets: str = "(",
    outToList:list=None,
) -> int:
    """
    Vytiskne blok textu s ohraničením nebo bez, podle volby
    
    Parameters:
        title_items Union[c_menu_block_items, List[str], List[Tuple[str, str], List[List[str]]]: Položky k vytisknutí, pokud je:
            - `c_menu_block_items` identický s `List[Tuple[str, str]]`
            - `str`, tak se vytiskne zleva doprava
            - `tuple`, tak se vytiskne index 0 zleva doprava a index 1 zprava doleva, pokud index je, pokud není je nahrazen ''
            - `list` = stejně jako tuple
        subTitle_items (List[str]): Položky k vytisknutí pod `title_items` (platí stejné typy jako pro `title_items`),  
            které budou odsazené `charSubtitle` pokud je uveden; pokud je prázdný řetězec `""`,
            mají stejné zarovnání jako `title_items`
        charObal (str): Znak ohraničení:  
            - pokud je prázdný řetězec `""`, ohraničení se nezobrazí
            - Pokud se jako znak ohraničení použije `'|'`, vytiskne se horní a dolní řádek znakem `'-'`, pouze tam kde je text mezi ohraničeními.
        leftRightLength (int): Počet znaků charObal na levé a pravé straně
        charSubtitle (str): Znak odsazení pro podtitulek, může být "" jinak se použije jako prefix + mezera
        eof (bool): True pokud se má přidat prázdný řádek na konec
        space_between_texts (int): Počet mezer mezi levým a pravým textem u tuple položek, výchozí je 3
        min_width (int): Minimální šířka menu
        rightTxBrackets (str): default = "(" typ závorky nebo odsazení, pokud:  
            - "(","[","{" tak se zobrazí závorky kolem pravého textu tzn např "xxx" bude "(xxx)
            - "" tak se text neupravuje
            - ":","-" tak budou použity jako odsazení, tzn např "xxx" bude ": xxx"
        outToList (list): Pokud je uveden, tak se výstup vytiskne/přidá do tohoto listu místo na obrazovku
        
    Returns:
        int: délka nejdelšího řádku
    
    """
    return c_menu.printBlok(title_items, subTitle_items, charObal, leftRightLength, charSubtitle, eof, space_between_texts, min_width, rightTxBrackets, outToList)
