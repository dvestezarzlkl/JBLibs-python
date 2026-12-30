# Terminálová menu JBLibs

Referenční kontrakt pro [c_menu.py](c_menu.py) a související dialogy
v [input.py](input.py), ověřený proti implementaci JBLibs 1.3.8.
`onRefresh` a `refreshItems` jsou nové v 1.3.1; původní lifecycle F5 zůstává.
Ubuntu je primární platforma, nativní Windows backend má stejný kontrakt menu.
Nevytvářej druhou smyčku vstupu, stránkování ani ANSI renderer ve spotřebiteli.

## Obsah

- [Které API použít](#které-api-použít)
- [Odvozená menu a společné záhlaví](#odvozená-menu-a-společné-záhlaví)
- [Životní cyklus a všechny hooky](#životní-cyklus-a-všechny-hooky)
- [Návraty akcí a onSelReturn](#návraty-akcí-a-onselreturn)
- [Přenos objektů a výsledků mezi menu](#přenos-objektů-a-výsledků-mezi-menu)
- [Kompletní c_menu_item](#kompletní-c_menu_item)
- [Záhlaví, bloky, barvy a sekce](#záhlaví-bloky-barvy-a-sekce)
- [Nastavení c_menu a možnosti přetížení](#nastavení-c_menu-a-možnosti-přetížení)
- [Ukončení nečinného menu](#ukončení-nečinného-menu)
- [Klávesnice, F5 a registrované akce](#klávesnice-f5-a-registrované-akce)
- [Výběr, stránkování, filtr a checkboxy](#výběr-stránkování-filtr-a-checkboxy)
- [Rozsah F3](#rozsah-f3)
- [Další metody a interní rozhraní](#další-metody-a-interní-rozhraní)
- [Ověření a vzory ze SysApps](#ověření-a-vzory-ze-sysapps)

## Které API použít

| Potřeba | API |
| --- | --- |
| Nabídka akcí, detail objektu, editor návrhu | Vlastní potomek `c_menu`, položky `c_menu_item`. |
| Výběr jednoho objektu, dlouhý seznam | `input.select()` s `select_item(data=object)`, případně `itemsOnPage`. |
| Více voleb s dočasným výběrem a uložením | `input.select_check()`, výsledek `SelectCheckResult`. |
| Více sloupců v seznamu | `table.render_table_rows()` + `TableField`; do položek patří původní objekty. Viz [table.md](table.md). |
| Titulní kontext, zarovnané hodnoty | `c_menu_block_items`, `title`, `subTitle`, `globalTitle`. |
| Nadpis skupiny akcí | `c_menu_title_label`. |
| Barvy / inverze | `term.text_color`, `en_color`, `text_inverse`, blokové nastavení barev. |
| Text, potvrzení, cesta | `input.get_input`, `confirm`, `selectFile`, `selectDir`. |

Samotné základní `c_menu` **automaticky nestránkuje ani nefiltruje** libovolnou
`self.menu`. Vestavěný stránkovaný adaptér používá `input.select(itemsOnPage=N)`:
PgUp/PgDn, Home/End a F3. Pro dlouhé seznamy použij tento adaptér. Počet řádků
stránky zvol podle dostupné výšky po odečtení záhlaví, patičky a stavových zpráv;
`itemsOnPage` udává počet pohyblivých řádků. Pro [záhlaví tabulky a akce](table.md#stránkovaná-tabulka)
nastav `still=True`. Při volbě limitu počítej i s jejich výškou na obrazovce.

## Odvozená menu a společné záhlaví

Základní `c_menu` lze použít přímo, ale pro aplikaci s více obrazovkami vytvoř
jeden vlastní derivát. Ten vlastní aplikační kontext a funkci pro společné
záhlaví; konkrétní menu používají jeho funkci a frameworkové bloky. Neduplikuj
formátování hostu, verze či režimu v každém podmenu. SysApps používá stejnou
myšlenku přes `basicTitle()` a společné pomocníky aplikace.

Následující příklad je celý a nemění externí data. Otevření menu patří do
vstupního bodu aplikace, proto je chráněné `__main__`.

```python
from dataclasses import dataclass
from libs.JBLibs.c_menu import (
    c_menu, c_menu_block_items, c_menu_item, c_menu_title_label, onSelReturn,
)
from libs.JBLibs.term import en_color, text_color


@dataclass
class Context:
    host: str
    version: str


class AppMenu(c_menu):
    def __init__(self, context: Context, heading: str) -> None:
        super().__init__(menu=[], title=heading, quitEnable=False)
        self.context = context
        self.heading = heading

    def update_header(self, status: str) -> None:
        self.title = c_menu_block_items([
            (text_color(self.heading, en_color.BRIGHT_CYAN), "c"),
        ])
        self.subTitle = c_menu_block_items([
            ("Host", self.context.host),
            ("Verze", self.context.version),
            ("Stav", status),
        ], rightBrackets=False)


class MainMenu(AppMenu):
    def __init__(self) -> None:
        super().__init__(Context("localhost", "1.0"), "Příklad")
        self.count = 0

    def onShowMenu(self) -> None:
        self.update_header(f"Počet akcí: {self.count}")
        self.menu = [
            c_menu_title_label(text_color("Operace", en_color.BRIGHT_BLUE)),
            c_menu_item("Zvýšit počitadlo", "a", self.increment,
                        atRight=str(self.count)),
            c_menu_item("Zpět", "b", lambda item: onSelReturn(endMenu=True)),
        ]

    def increment(self, item: c_menu_item) -> onSelReturn:
        self.count += 1
        return onSelReturn(ok="Počitadlo změněno.")


if __name__ == "__main__":
    MainMenu().run()
```

Sdílený objekt může obsahovat katalog, klienta služby či cache. Jednu instanci
předávej konstruktorům podmenu. Zobrazení čte snímek; mutace zneplatní příslušnou
cache, F5 ji může obnovit přes `onRefresh`. Rozpracovaný návrh editoru udržuj na
instanci; nepřepisuj jej v `onShowMenu`.

## Životní cyklus a všechny hooky

Hooky přepisuj jako **metody instance**, tedy `def onShowMenu(self)`. Framework
volá navázanou metodu bez dalších argumentů. Pokud hook přiřadíš na instanci
(`menu.onShowMenu = callback`), callback přijímá **nula argumentů**. Akce položek
a `keyBind` naproti tomu dostávají vybranou položku.

| Hook | Kdy se volá | Výsledek a chyby |
| --- | --- | --- |
| `onEnterMenu(self)` | Jednou na každé volání `run(item)`, po nastavení `_runSelItem` / `_mData`, před prvním obrazem. Opakované otevření stejné instance jej zavolá znovu. | `None` pokračuje; přesné `False` ukončí bez chyby a bez `onExitMenu`; libovolný `str` ihned vrátí tento string z `run`; `onSelReturn(endMenu=True)` ihned vrátí jeho `err` nebo `None` (také bez exit hooku). Ostatní `onSelReturn` se uloží do `lastReturn` a zobrazí. `Exception` ukončí `run` chybovým stringem. |
| `onShowMenu(self) -> None` | Před sestavením celého obrazu, jen když `menuRecycle=True`. Při vstupu, F5, po běžné akci i návratu z podmenu. | Sestav `title`, `subTitle`, `menu`, `afterTitle`, `afterMenu`. Návrat se nepoužívá. `Exception` se zaloguje a zobrazí; menu může pokračovat. |
| `onShownMenu(self) -> None` | Ve stejném recyklu jako `onShowMenu`, po výpočtu/poskládání menu, před čtením klávesy. | Návrat se nepoužívá. Nejde o garantovaný bod po fyzickém zobrazení: rámec se odešle na stdout až po tomto hooku. `Exception` se zobrazí a zaloguje. |
| `onRefresh(self) -> onSelReturn \| None` | **Od 1.3.1**, pouze ve vestavěné větvi F5, před následným `onShowMenu` a `onShownMenu`. | Obnov sdílená externí data. `onSelReturn` nastaví `lastReturn`; `err`/`ok` se vykreslí. `endMenu` se v této větvi nevyhodnocuje. `Exception` se převede na `onSelReturn(err=...)`. Bez hooku platí původní recyklace. |
| `onExitMenu(self) -> bool \| str \| None` | Pokus o návrat přes ESC, Ctrl+C při čekání, akci s `endMenu=True` nebo registrovanou akci s `endMenu=True`. | Přesné `False` zakáže návrat, nastaví hlášku o zrušení a menu pokračuje. `str` ukončí s tímto výsledkem `run`. `None` / ostatní povolí konec. `Exception` se zaloguje, uloží jako chyba a konec neblokuje. |

```text
run(item)
  -> _runSelItem = item, _mData = item.data (nebo None)
  -> onEnterMenu()
  -> menuRecycle=True: onShowMenu() -> sestavení rámce -> onShownMenu()
  -> odeslání rámce -> čekání na klávesu

šipka / psaní choice -> překreslení, bez onShowMenu/onShownMenu
F5                  -> onRefresh() -> menuRecycle=True -> zobrazovací hooky
akce položky        -> onSelect(item) -> normalizace výsledku
                    -> onAfterSelect(result, item) -> případný onExitMenu()
                    -> menuRecycle=True -> zobrazovací hooky
podmenu             -> child.run(item) -> onAfterSelect(result, item)
                    -> menuRecycle=True -> zobrazovací hooky rodiče
```

Přesné `False` z `onSelect` přeskočí `onAfterSelect` a vyhodnocení `endMenu`;
recyklace se přesto nastaví ve `finally`. `menuRecycle` framework po vykreslení
resetuje. Není to veřejný „F5 event“: stejný příznak používá několik cest,
proto podle něj nerozlišuj původ obnovy.

`globalTitle` callable se vyhodnocuje při **každém** překreslení včetně šipek;
má být levný a číst již připravený kontext. Ctrl+C vzniklé uvnitř běžící akce
se nepolyká; její vlastní `finally`/cleanup musí zůstat funkční. Výchozí Quit
volá `exit(0)` a exit hook obchází; pro návrat z editoru použij `endMenu=True`.

## Návraty akcí a onSelReturn

### Výsledek onSelect(item)

| Návrat | Chování frameworku |
| --- | --- |
| `onSelReturn()` | Zůstat bez zprávy, zavolat `onAfterSelect`, znovu sestavit menu. |
| `onSelReturn(ok="Hotovo")` | Totéž, zobrazit zelenou informaci pod menu. |
| `onSelReturn(err="Chyba")` | Totéž, zobrazit červenou chybu. |
| `onSelReturn(data=obj)` | Předat `obj` v `result.data` do `onAfterSelect`; samotné `data` nic neukládá. |
| `onSelReturn(endMenu=True)` | Po `onAfterSelect` požádat `onExitMenu` o návrat z aktuálního menu. Neznamená ukončení procesu. |
| `None` | Normalizuje se na prázdný `onSelReturn`, zavolá se `onAfterSelect`, vyčistí se výběr a provede recyklace. |
| přesné `False` | Normalizuje se na prázdný `onSelReturn`, pokračuje se bez `onAfterSelect`, bez exit kontroly a bez běžného resetu vybrané položky. Recyklace proběhne. **Neznamená konec menu ani chybovou zprávu.** |
| `str` začínající `OK` bez rozlišení velikosti | Kompatibilní zkratka pro `onSelReturn(ok=celý_string)`. Prefix se neodstraňuje. |
| jiný `str` | Kompatibilní zkratka pro `onSelReturn(err=string)`. |
| jiné hodnoty včetně `True` | Normalizují se na prázdný `onSelReturn`. Nepoužívej je jako řídicí API. |
| `Exception` | Zaloguje se a převede na chybový `onSelReturn`; následuje `onAfterSelect`. |

Nové akce mají vracet výslovný `onSelReturn`; stringové zkratky jsou kompatibilita.
`False` má jiný význam v `onSelect`, `onEnterMenu` a `onExitMenu`.

### Objekt onSelReturn

```python
onSelReturn(err="", ok="", data=None, endMenu=False)
```

| Člen | Význam |
| --- | --- |
| `err: str` | Chybová hláška. `hasError` je `bool(err)`. |
| `ok: str` | Informační hláška. Je-li nastaveno `err` i `ok`, renderer zobrazí obě. |
| `data: Any` | Výsledek akce pro `onAfterSelect`, nezaměňuj s původním `item.data`. |
| `endMenu: bool` | Žádost o zavření aktuálního menu přes exit hook. |
| `errRet(err, endMenu=None) -> onSelReturn` | Změní `err`, volitelně `endMenu`, vrátí tentýž objekt pro řetězení. `ok` nemaže. |
| `okRet(ok, endMenu=None) -> onSelReturn` | Změní `ok`, volitelně `endMenu`, vrátí tentýž objekt. `err` nemaže. |
| `hasError: bool` | Property, nikoliv metoda. |
| `repr(result)` | Diagnostická reprezentace zahrnuje `data`; neukládej do něj secrets, které by se mohly zalogovat. |

`onAfterSelect(result, item) -> None` dostane normalizovaný `onSelReturn` a
původní položku. Může objekt změnit (včetně `endMenu`); vlastní návrat se
ignoruje. Jeho `Exception` nastaví `result.err`. Při přímém podmenu dostane
`onSelReturn(err=child_error)` nebo prázdný výsledek, nikoli libovolný objekt dítěte.

**Hlášky z uzavíraného menu se automaticky nepřenášejí rodiči.** Běžné
`onSelReturn(err="...", endMenu=True)` samo vrátí z `run()` `None`, pokud exit
hook neurčí jinak. Pro chybu vrácenou rodiči vrať string z `onExitMenu`, nebo
proveď vlastní volání `child.run(item)` a explicitně zpracuj výsledek. Pro
strukturovaný výsledek použij vlastnost instance dítěte (viz příklad níže).

### Nezaměňovat tři různé návratové typy

| Typ | Kdo jej vrací | Jak číst |
| --- | --- | --- |
| `c_menu.onSelReturn` | Aplikační akce/hooky menu. | `.err`, `.ok`, `.data`, `.endMenu`, `.hasError`. |
| `input.selectReturn` | `input.select()`; objekt výsledku existuje i při zrušení. | `.item` je zvolený `c_menu_item` nebo `None`, `.calcWidth` poslední šířka. Kontroluj `.item`, ne pravdivost celého výsledku. |
| `input.SelectCheckResult` | `input.select_check()`, případně `None` při ESC. | `.selected` tuple klíčů, `.saved` zda byla potvrzena volba Uložit. |

## Přenos objektů a výsledků mezi menu

`c_menu_item.data` může být hodnota, dataclass, objekt modelu nebo sdílený
kontext. Framework jej nekopíruje a neserializuje. Neodvozuj identitu z labelu
(ten může být zkrácený či obarvený) a nehledávej objekt znovu podle čísla řádku.

| Cesta | Kde se vstup objeví |
| --- | --- |
| `c_menu_item(..., self.action, data=obj)` | `action(self, item)` čte `item.data`. |
| `c_menu_item(..., ChildMenu(), data=obj)` | Framework volá `child.run(item)`; před `onEnterMenu` nastaví `child._runSelItem = item` a `child._mData = item.data`. |
| `child.run(item)` z vlastního callbacku | Stejný přenos jako přímé podmenu, ale návrat a další akce zpracuje vlastní callback. |
| `child.run()` bez položky | `_runSelItem` a `_mData` se resetují na `None`; běžné vlastní vlastnosti instance zůstávají. |
| `select_item(label, data=obj)` | `select(...).item.data`; selektor vrátí interní `c_menu_item`, nikoli zaručeně původní `select_item` instanci. |
| `onSelReturn(data=result)` | `onAfterSelect(result, item)` čte `result.data`. Automaticky se nenaváže na vlastnost podmenu. |

Aktuální API nemá veřejnou property `mData`. Správné jméno je **`_mData`**.
Neexistuje ani smluvní veřejná property `selectedItem`; pro výsledek použij
`getLastSelItem()` nebo výsledek `select()`. `_selectedItem` je interní stav.

Příklad mapování vstupu na vlastní typovanou property a vrácení návrhu rodiči:

```python
from dataclasses import dataclass, replace
from libs.JBLibs.c_menu import c_menu, c_menu_item, onSelReturn


@dataclass(frozen=True)
class Profile:
    name: str
    enabled: bool = True


class ProfileMenu(c_menu):
    def __init__(self) -> None:
        super().__init__(menu=[], title="Profil", quitEnable=False)
        self.profile: Profile | None = None
        self.result: Profile | None = None

    def onEnterMenu(self) -> str | None:
        self.result = None
        if not isinstance(self._mData, Profile):
            return "Podmenu vyžaduje objekt Profile."
        self.profile = self._mData
        return None

    def onShowMenu(self) -> None:
        assert self.profile is not None
        self.subTitle = self.profile.name
        self.menu = [
            c_menu_item("Přepnout návrh", "t", self.toggle,
                        atRight="ON" if self.profile.enabled else "OFF"),
            c_menu_item("Použít návrh", "s", self.save),
        ]

    def toggle(self, item: c_menu_item) -> onSelReturn:
        assert self.profile is not None
        self.profile = replace(self.profile, enabled=not self.profile.enabled)
        return onSelReturn()

    def save(self, item: c_menu_item) -> onSelReturn:
        self.result = self.profile
        return onSelReturn(endMenu=True)


class CatalogMenu(c_menu):
    def __init__(self) -> None:
        super().__init__(menu=[], title="Katalog", quitEnable=False)
        self.profile = Profile("example")
        self.editor = ProfileMenu()

    def onShowMenu(self) -> None:
        self.menu = [c_menu_item(
            self.profile.name, "p", self.editor, self.after_edit,
            data=self.profile,
        )]

    def after_edit(self, result: onSelReturn, item: c_menu_item) -> None:
        if not result.hasError and self.editor.result is not None:
            self.profile = self.editor.result
            result.ok = "Návrh převzat do katalogu."
```

Zde se předává immutable návrh a uložení vlastní rodič. Pokud místo něj předáš
mutable objekt a dítě jej mění na místě, změny rodič uvidí i po ESC. Pro editor
s možností zrušení drž samostatný návrh, ukládej až po explicitním potvrzení.
`onEnterMenu` se volá při každém otevření; resetuj v něm starý výsledek, aby
ESC při dalším otevření nevrátil předchozí uložený návrh.

## Kompletní c_menu_item

```python
c_menu_item(
    label="", choice="", onSelect=None, onAfterSelect=None, data=None,
    enabled=True, hidden=False, atRight="", isTitle=False,
    labelJustify="l", minW=0, clearScreenOnSelect=True, processingText=None, still=False,
)
```

| Parametr / vlastnost | Kontrakt |
| --- | --- |
| `label` | Jednořádkový popisek; barvy přes `text_color`. Getter přidává zarovnání/dekoraci, takže pro identifikaci používej `data`. Zalamování dlouhých údajů řeš samostatnými informačními řádky. |
| `choice` | Neprázdná zkratka výběru. Menu normalizuje na lowercase a ořízne okraje. Musí být unikátní mezi viditelnými povolenými položkami včetně Back/Quit. Víceznakové zkratky se postupně píší a potvrzují Enterem. |
| `onSelect` | Callable přijímající `c_menu_item`, nebo **instance** `c_menu` jako podmenu. Třídu samotnou nejprve instancuj. `c_menu_item(text)` bez choice/callbacku je informační řádek. Nenastavuj neprázdné choice bez platné akce. |
| `onAfterSelect` | Callable `(onSelReturn, c_menu_item) -> None`; po akci i návratu z přímého podmenu. Podrobnosti výše. |
| `data` | Libovolná referencovaná vstupní hodnota; automatický přenos do `_mData` podmenu. |
| `enabled` | `False`: zůstane vidět, ale nelze vybrat a nevykreslí se zkratka. Stav aplikace uváděj explicitně v labelu/atRight; disabled samo neznamená OFF. |
| `hidden` | `True`: skryje a vyřadí z výběru. |
| `still` | Od 1.3.2 boolean. Ve stránkovaném `select()` zachová řádek na každé stránce na původním místě. Viditelnost a oprávnění k výběru řídí dál `hidden`, `enabled` a `choice`. Výchozí hodnota je `False`. |
| `atRight` | Krátká hodnota/stav/počet zarovnaný vpravo. Dlouhý text roztáhne celé menu, automaticky se nezkracuje. |
| `isTitle` | Property zapne titulkovou dekoraci a vyprázdní choice. Pro sekci přednostně `c_menu_title_label`. |
| `labelJustify` | Konstruktorový název pro property **`justifyLabel`**. `l`/`r`/`c`: vlevo/vpravo/střed uvnitř šířky labelu; neplatná hodnota se chová jako `l`. |
| `minW` | Property minimální šířky labelu 0–100 včetně ANSI-aware zarovnání. Nenastavuje maximální šířku ani šířku terminálu. |
| `clearScreenOnSelect` | Výchozí `True`: smaže obrazovku před callable akcí. Přímý přechod do podmenu maže obrazovku nezávisle. |
| `processingText` | `None` dědí `c_menu.processingText`, `""` vypne odezvu, jiný text přepíše. `{value}` a `%v%` jsou label vybrané položky bez barev. Zpráva se vypíše/flushne před callable prací. Přímá podmenu ji nevypisují. |
| `isTitleInverse` | Property bez konstruktorového parametru, výchozí `False`. Inverze titulkové položky při `isTitle=True`. |

`None` v `menu` je prázdný řádek. `c_menu_title_label(label, still=False)` je centrovaný
nadpis sekce s minimální šířkou 50; renderer vloží prázdný řádek před i za něj.
`c_menu_item("-")` a další jednoznakové oddělovače `* - . _ + = ~` využívají
společný renderer. Neopírej identitu položky o `==`: porovnání položek používá
zobrazované a akční atributy, nikoli `data` jako stabilní identifikátor.

## Záhlaví, bloky, barvy a sekce

Výsledná obrazovka má pořadí: `globalTitle` + `title` ve společném horním bloku,
`subTitle`, `afterTitle`, položky menu, `afterMenu`, zprávy `lastReturn`, prompt.
`afterTitle` je **před volbami**, nikoli za nimi.

```python
from libs.JBLibs.c_menu import c_menu, c_menu_block_items, c_menu_title_label
from libs.JBLibs.term import en_color, text_color

heading = c_menu_block_items([
    (text_color("SSH profily", en_color.BRIGHT_CYAN), "c"),
    "-",
    ("Konfigurace", "/example/config"),
], rightBrackets=False)
status = c_menu_block_items([
    ("Agent", "5 identit"),
], blockColor=en_color.BRIGHT_GREEN)
group = c_menu_title_label(text_color("Identity", en_color.BRIGHT_BLUE))
menu = c_menu(menu=[group], title=heading, subTitle=status, quitEnable=False)
menu.afterTitle = ["Volba pracuje s aktuálním snímkem."]
menu.afterMenu = [("Obnova", "F5")]
```

### c_menu_block_items

```python
c_menu_block_items(items=None, rightBrackets=None, blockColor=None, blockInverse=False)
```

| Člen / vstup | Chování |
| --- | --- |
| `items` | String jako jeden řádek, list/tuple řádků nebo jiný `c_menu_block_items`. Čísla apod. v tuple nejprve převeď na string. |
| řádek `"Text"` | Levý text bez pravé hodnoty. Multiline ve stringu se při formátování rozdělí. |
| řádek `("Název", "Hodnota")` | Levá a pravá část, ANSI-aware společné zarovnání. |
| řádek `("Nadpis", "c")` | Speciální hodnota pravé části: centrování nadpisu, pravé `c` se nevykreslí. |
| řádek `"-"` apod. | Vodorovný oddělovač v šířce bloku; podporované znaky `* - . _ + = ~`. |
| řádek `" "` | Prázdný řádek. `append(None)` naopak nic nepřidá; `None` uvnitř listu pro konstruktor/extend není podporované. |
| `rightBrackets=None` | Použít výchozí závorkování volajícího rendereru. |
| `rightBrackets=False` | Vypnout závorky kolem pravých hodnot. |
| `rightBrackets=")"` atd. | Setter přijímá **uzavírací** znak `) ] } > / \\ |`. Historická nesrovnalost: interní `getBrackets` pracuje s otevíracím znakem a asymetrické uzavírací znaky neumí převést. Pro vypnutí použij `False`, pro standardní kulaté závorky ponech `None`; vlastní styl řeš přímo `printBlock(..., rightTxBrackets="[")`. |
| `blockColor` | `en_color` nebo `None`, barva řádků celého bloku. Pro různé barvy polí používej `text_color` v konkrétních buňkách. |
| `blockInverse` | Inverze celého bloku. |
| `append(row)`, `extend(rows)`, `clear()` | Mění blok a vracejí `self` pro řetězení. `extend(other_block)` přebírá také jeho závorky/barvu/inverzi. |
| `block[i]`, přiřazení/smazání indexu, iterace, `len(block)` | Práce s řádky. `block()` vrací přímo interní list; raději používej metody bloku. |

`globalTitle` může být stejný blok, string, seznam řádků nebo callable bez
argumentů, který je vrátí. Nastavuje se na **`c_menu.globalTitle`**, renderer
čte tuto základní třídu. `showGlobalTitle=False` jej skryje v konkrétní instanci.
Při dočasném nastavení ulož předchozí hodnotu a obnov ji ve `finally`.
Při spojení globálního a lokálního title se použije blokový styl lokálního title.

Barvy ani tabulky nedělej ručními ANSI sekvencemi/f-string sloupci.
`TableField(max_width=...)` omezí sloupce; callback `on_done` může obarvit již
naformátovanou hodnotu. Detail nech ukázat plnou cestu/jméno, data položky drží
originál i při zkrácení. Praktický příklad je v [table.md](table.md).

## Nastavení c_menu a možnosti přetížení

```python
c_menu(menu=[], minMenuWidth=None, esc_is_quit=None,
       quitEnable=True, title="Menu", subTitle="")
```

V konstruktoru předávej vlastní seznam (nepřidávej položky do sdíleného defaultu).
`title` a `subTitle` konstruktor přijímá jako string nebo `c_menu_block_items`.
Parametry konstruktoru mají přednost: např. pouhá class deklarace `title=...`
či `menu=[...]` se při výchozím `super().__init__()` přepíše. Vlastní záhlaví
předej do `super`, nastav za ním nebo sestav v `onShowMenu`.

| Nastavení / stav | Výchozí hodnota a použití |
| --- | --- |
| `menu` | Vlastní list položek / `None` / sekcí. Může být znovu sestaven v `onShowMenu`. |
| `title`, `subTitle` | Bloky nebo stringy. Za běhu renderer přijímá i listy řádků; pro nový kód preferuj explicitní bloky. |
| `afterTitle`, `afterMenu` | Výchozí `""`; string (rozdělí se na řádky), blok nebo seznam řádků, vykreslení bez horního rámečku. |
| `minMenuWidth` | Výchozí 0; konstruktor omezí 0–100, nenulové hodnoty pod 20 zvedne na 20. Je to minimum, ne maximální šířka. Rodič jej může zvětšit při vstupu do přímého podmenu. |
| `ESC_is_quit` | Výchozí `True`; `esc_is_quit=None` zachová class nastavení. `True` povolí ESC a nahradí viditelný Back informačním řádkem ESC. `False` samotné ESC bez rozepsané volby ignoruje. Ctrl+C při čekání zůstává samostatnou exit cestou. |
| `choiceBack` | Výchozí položka `b` s `endMenu=True`; přidává se jen při `ESC_is_quit=False`. `None` ji skryje. |
| `choiceQuit` | Výchozí `q` volá `exit(0)` celého procesu. `quitEnable=False` ji vypne; lze přepsat na vlastní návratovou akci nebo `None`. Pozor na kolizi `q` v položkách. |
| `processingText` | Výchozí lokalizovaná zpráva před akcí; class nebo instance ji může přepsat. Nedávej do zpětné vazby hesla/tokeny. |
| `globalTitle`, `showGlobalTitle` | Sdílený kontext všech menu / viditelnost v instanci, viz výše. |
| `setInputMessageWitthToLastCalc` | **Přesný historický pravopis.** Výchozí `True`: aktualizuje `input.setMinMessageWidth` podle poslední šířky menu. |
| `menuRecycle` | Příznak přestavění zobrazovacími hooky. Ručně nastav např. z registrované klávesy; běžná akce jej nastavuje sama. |
| `lastReturn` | Poslední normalizovaná zpráva/výsledek. Maže se při zpracování nové klávesy; není to trvalý výsledkový model aplikace. |
| `_runSelItem`, `_mData` | Kontext aktuálního `run(item)`, dostupný již v `onEnterMenu`. Mapuj na vlastní typovanou property. |
| `_selectedItem`, `_lastCalcMenuWidth` | Interní aktuální výběr / šířka; čti přes `getLastSelItem`, `getCalcWidth`. |

Doporučené přetížení: pět hooků, vlastní pomocníky typu `update_header` nebo
`basicTitle`, aplikační akce a kontext. Pokud přetížíš `run`, zachovej parametr
`item` a návrat `str | None`, volej `super().run(item)` a globální změny obnovuj
ve `finally`. `onAfterSelect` je hook **položky**, nikoli automatická metoda menu.

## Ukončení nečinného menu

Od 1.3.3 může kořenové menu nastavit `idleExitCheck(state: MenuIdleState) -> bool`.
Kontrola běží jednou za sekundu při čekání na klávesu a zdědí ji i podmenu
otevřená přes `run()`. Bez kontroly se zachová původní blokující vstup.
`state.menus` je tuple otevřených menu od kořene a `state.idle_seconds`
měří současné čekání na vstup. Klávesa, návrat z akce i otevření podmenu
začnou nové čekání. Politika se nevolá během callbacku ani vstupního dialogu.

Přesné `True` požádá o ukončení celé této relace menu. Framework žádost povolí
jen při `state.safe_to_close`. **Všechna** menu v řetězci musí mít
`idleExitSafe is True`. Výchozí `idleExitSafe=False`
chrání neznámý stav a rozpracované editory. Vlastnost lze vypočítávat z draftu.

```python
class Overview(c_menu):
    idleExitSafe = True

class Editor(c_menu):
    @property
    def idleExitSafe(self) -> bool:
        return self.draft == self.saved

root = Overview(menu=[], quitEnable=False)
root.idleExitCheck = lambda state: state.idle_seconds >= 900
```

Označ jen menu, jehož celý stav smí zaniknout. Pokud volající očekává výsledek
nebo dokončuje změnu po návratu z dítěte, nech daný řetězec chráněný.
Selektory, checkboxy a běžné vstupy se automaticky nepřihlašují k idle exit.
Od 1.3.4 se při idle odchodu volá normální `onExitMenu` od dítěte ke kořeni.
Bezpečný stav musí znamenat, že tento hook nepotřebuje potvrzení ani ukládání
návrhu. `False`, chybový string nebo výjimka ukončování zastaví v daném menu.
To pokračuje se zachovaným stavem bez opakovaného `onEnterMenu`.
Dříve opuštěná čistá podmenu už jsou zavřená. Změněný draft musí předem
vracet `idleExitSafe=False`, aby se automatický pokus vůbec nedostal k dialogu.
Úklid zdrojů vlastní `finally`, které se při ukončení normálně provede.
Soukromý řídicí návrat rozvine stack až ke kořenovému `run()`, takže se
nespustí kód ukládající návrh po návratu z podmenu ani `onAfterSelect`.
Kořen vrátí `None`. Chyba politiky menu ponechá běžet.
Pravidla odpojení terminálu nebo systémových operací patří volající aplikaci.
SysApps přidává vlastní ověření Screen a procesního zámku.

`term.getKey(..., timeout=seconds)` podporuje volitelný kladný čas.
Vypršení vrací `None`, zatímco zrušení přes ESC zůstává `False`.
Terminál se obnoví i po timeoutu. Aplikace nemá vytvářet vlastní smyčku
čtení kláves jen kvůli měření nečinnosti.

## Klávesnice, F5 a registrované akce

| Vstup | Základní chování |
| --- | --- |
| Nahoru / dolů | Přesun mezi povolenými viditelnými položkami s choice, cyklicky. |
| Znaky choice, pak Enter | Vyberou a spustí položku. Samotné napsání jednoznačné zkratky ji zvýrazní; **Enter spustí akci**. Prefix delší choice nechává rozepsaný vstup. |
| Backspace | Odebere znak rozepsané volby. |
| ESC | Nejdřív smaže rozepsanou volbu, jinak podle `ESC_is_quit` požádá o návrat. |
| F5 | Vestavěná obnova, od 1.3.1 nejdřív volitelný `onRefresh`, potom `menuRecycle=True`. |
| Ctrl+C při čekání | Pokus o návrat přes `onExitMenu` bez tracebacku. |
| Tab / mezera | Základní menu ignoruje. |
| Ostatní escape tokeny | Po případném registrovaném handleru se ignorují, nevydávají se za ESC/Back. |

`term.getKey` normalizuje Ubuntu/Windows a CSI/SS3 varianty. Samostatný ESC se
odlišuje od escape sekvence v omezeném okně; aplikace nemá vlastní dekodér.

`keyBind(key, callback)` registruje handler na konkrétní instanci:
`callback(selected_item_or_none) -> onSelReturn | None`. `keyUnbind(key)` jej
odstraní. Použij `TerminalKey.PAGE_UP.value`, `PAGE_DOWN`, `HOME`, `END`, `F3`
z `term.py`, případně jinou podporovanou sekvenci. Handleru může přijít `None`;
ověř jej před použitím `.data`.

`None` z handleru zůstává v menu, samo nenastaví `menuRecycle`. Pro změnu
položek nastav `self.menuRecycle=True`. `onSelReturn` nastaví zprávu; `endMenu`
se řídí exit hookem. Jiné návratové typy nejsou podporovaný kontrakt handleru.
Vstup neprochází callbacky položky a nemá automatický processing feedback.
Vestavěné ESC, F5, Backspace, šipky, Enter/Tab a mezera mají přednost před
registrovaným handlerem; **`keyBind` není způsob přepsání F5**.

## Výběr, stránkování, filtr a checkboxy

### select a selectReturn

```python
from libs.JBLibs.input import select, select_item

profiles = [{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}]

def build_choices():
    return [select_item(row["name"], data=row) for row in profiles]

def choose_profile():
    result = select(None, build_choices(), title="Profily", itemsOnPage=8)
    return result.item.data if result.item is not None else None
```

Úplná signatura:

```python
select(msg, items, minMessageWidth=0, title=TXT_SELECT_TITLE, subTitle="",
       processingText=None, itemsOnPage=0, refreshItems=None,
       filterMatch=None, filterScope=FilterScope.FULL)  # -> selectReturn
select_item(label, choice="", data=None, still=False, atRight="")
```

`items` je neprázdný list `select_item`, `None`, `c_menu_title_label` nebo
informačních `c_menu_item` bez choice/obou callbacků. Skutečná volba musí být
`select_item`; jiné akční `c_menu_item` nejsou vstupní API selektoru.
Prázdné `choice` dostane číslo, explicitní choice se ořízne na osm znaků.
Pro vlastní zkratky dodrž unikátnost; nemíchej kolidující explicitní/automatická čísla.
`msg=None` skryje zprávu nad seznamem. `title`/`subTitle` mohou být bloky.
`processingText` se vypíše po přijetí výsledku a odstranění výběrového menu.
ESC vrátí objekt `selectReturn(item=None, calcWidth=...)`, nevypíše vybranou volbu.

| `itemsOnPage` | Chování |
| --- | --- |
| `0` (výchozí) | Původní běžný výběr bez stránkování/filtru. |
| celé číslo `1`–`100` | Vestavěné stránkování; PgUp/PgDn předchozí/další, Home/End první/poslední, F3 filtr. `bool` není platná velikost. |

### Rozsah F3

F3 hledá všechna zadaná slova v libovolném pořadí, bez ohledu na velikost
písmen a diakritiku. Například `new ap` najde `new21_dalas_ap1`. Zahrnuje
popisek, text vpravo a celé formátované sloupce tabulky před zkrácením.
Údaje z `.data` do hledání automaticky nevstupují. Prázdný dotaz filtr zruší.
Esc a neplatný výraz zachovají předchozí filtr. Zkratky i data zůstávají stejné.

Regulární výraz začni `re:`, například `re:^srv[0-9]+`. Kvůli starším zkratkám
se u jednoslovného dotazu rozpozná také úvodní `^`, koncový `$`, `[` nebo `|`.
Běžná IP adresa se hledá doslovně.

Od 1.3.8 nastav `menu.filterScope` na instanci `c_menu` nebo předej stejný
parametr funkci `select`. Používej hodnoty výčtu `FilterScope` z `c_menu`.

| Rozsah | Co F3 prohledává |
|---|---|
| `FilterScope.FULL` (výchozí) | Popisek nebo vybrané veřejné buňky a navíc `atRight`. |
| `FilterScope.BODY` | Jen popisek nebo vybrané veřejné buňky. Hodnota vpravo zůstává viditelná. |

```python
from libs.JBLibs.c_menu import FilterScope, c_menu, c_menu_item
from libs.JBLibs.input import select, select_item

overview = c_menu([])
overview.filterScope = FilterScope.BODY
overview.filterText = "online"
assert not overview.filter_matches(c_menu_item("Praha", atRight="Online"))

def choose_host():
    return select(None, [select_item("Praha", "p", atRight="Online")],
                  itemsOnPage=20, filterScope=FilterScope.BODY)
```

Oba režimy respektují [výběr sloupců](table.md#sloupce-pro-f3) v rendereru.
Zkratky, skryté položky a obsah `.data` do výchozího hledání nevstupují.
Vlastní `filterMatch` nebo přepsané `filter_matches` určuje shodu samo.
Při F5 se použije stejný rozsah na nově sestavené řádky.

Stránkovaný `select` váže F3 na `c_menu.set_filter`. Pro vlastní zdroj dat lze
předat `filterMatch=lambda item, query: query.search(item.data.public_name)`.
V potomkovi `c_menu` lze přepsat `filter_matches(item)` a `on_filter_changed()`,
v konstruktoru zavolat `self.bind_filter(prompt, note)` pro obě podoby F3
a při sestavení řádků použít `self.filter_matches(item)`. Pro tabulku,
která filtruje před formátováním, použij `self.pattern.search(text)` nad
vybranými veřejnými poli, pokud `self.pattern` není `None`. `self.filterText`
obsahuje aktuální dotaz. Ve stránkovaném výběru jsou tyto kroky už zapojené.
Filtr zahrne i odpovídající informační řádky. Běžné oddělovače a nadpisy
sekcí se zobrazují pouze bez filtru.

`still=True` na `select_item`, `c_menu_item` a `c_menu_title_label` ponechá
položku v původním pořadí mimo filtr, počet i limit stránky. Platí také
při nulové shodě. Pro stálou mezeru použij `c_menu_item("", still=True)`.
Při více stránkách ukazuje patička číslo stránky a rozsah ve filtrovaném
seznamu. Šedá označuje nedostupný směr. PgUp/PgDn na krajích zůstanou
na aktuální položce. Při jediné stránce patička skryje stránkové klávesy
a PgUp/PgDn cyklicky posouvají výběr jako šipky. F3 a F5 jsou stále dostupné.

**Od 1.3.1** lze přidat `refreshItems=provider`, callable bez argumentů, který
při F5 vrátí nový list stejných typů položek. Obnov v něm sdílený snímek a
sestav nové volby. Běžné šipky, stránkování, filtr ani ESC provider nevolají.
Filtr zůstane, stránka se omezí na platný rozsah, starý vybraný objekt se zruší.
Chyba provideru zachová staré řádky a zobrazí chybu. Funguje i bez stránkování.
Bez provideru F5 používá původní zobrazovací lifecycle nad původním seznamem.
Funkce nerozhoduje o doménové cache ani automatickém ukládání.

#### Shoda s JBCore

Společná [testovací data](tests/filter_examples.json) čte Python i ověřovací
skript pro skutečnou třídu JBCore. Spusť z kořene JBLibs s cestou k vlastnímu
ověřenému checkoutu JBCore.

```text
python -m unittest tests.test_choice_processing
node tests/check_jb_fulltext.cjs /path/to/JBCore_zlkl/libraries/dvestezar/js/JBFullTextTable.js
```

Oba filtry normalizují text přes NFD a hledají všechna slova. JBCore odstraňuje
značky U+0300 až U+036F, používá `toLowerCase()`, dělí na mezerách a zapíná
JavaScript RegExp přepínačem. JBLibs odstraňuje kombinující značky, pro slova
používá `casefold()` a dělí i na tabulátorech a dalších bílých znacích.
Proto `STRASSE` najde `Straße` v terminálu. Python používá `re.IGNORECASE`,
prefix `re:` a výše popsané zkratky. Výraz se před kompilací nepřevádí na
malá písmena. U odlišných výsledků je v testovacích datech zvlášť hodnota `js`.

### select_check a SelectCheckResult

```text
select_check(message, choices, current, *, title, save_label, clear_label,
             width=0, context=None, manage_label=None)  # -> SelectCheckResult | None
```

`choices` jsou `select_item` s unikátními stringy v `.data`; `current` je tuple
klíčů. Dialog vlastní dočasný výběr a používá tentýž `select()`. Clear vyprázdní
jen návrh, Save vrací `SelectCheckResult(selected=tuple_klíčů, saved=True)` v
pořadí nabídky. Volitelná Manage akce vrací `.saved=False`; ESC vrací `None` a
původní hodnoty nemění. `context(selected)` může dodat blok informací. Teprve
volající rozhodne, zda a kam výsledek uloží. `select_check` nemá vlastní parametry
`itemsOnPage`/`refreshItems`; nepředávej mu je.

## Další metody a interní rozhraní

| Metoda | Použití / návrat |
| --- | --- |
| `run(item=None) -> str \| None` | Otevření menu. `None` je běžný konec, string chyba přenesená rodiči. Nevrací `onSelReturn` ani libovolná `data`. |
| `getLastSelItem() -> c_menu_item \| None` | Poslední stále uložený výběr. Při ESC se výběr čistí; pro návrat dat výběrového dialogu používej `select`. |
| `getCalcWidth() -> int` | Poslední spočtená šířka; správný název je `getCalcWidth`, nikoli `getCalcMenuWidth`. |
| `searchItem(choice) -> (item_or_none, has_longer_prefix)` | Vyhledání povolené viditelné položky podle normalizované zkratky. Druhá hodnota značí prefix delší choice. |
| `nextItem(forward=True) -> None` | Cyklicky posune interní výběr; přeskočí disabled, hidden, prázdné choice. |
| `checkItemChoice(list) -> list[str] \| None` | Diagnostika duplicitních povolených viditelných zkratek; renderer při duplicitě vyvolá chybu. |
| `keyBind`, `keyUnbind` | Registrované klávesy, viz výše. |
| `c_menu.processList(...) -> (list[str], int)` | Nízká úroveň ANSI-aware formátování bloku; přednostně používej `c_menu_block_items` a `printBlock`. |
| `c_menu.printBlok(...) -> int` | Nízká úroveň ohraničení a výpisu; přesný historický název `printBlok`. Modulový wrapper se jmenuje **`printBlock`**. |
| `c_menu.getBrackets(b) -> (left, right)` | Otevírací `(`, `[`, `{`, `<`, symetrické `/`, `\\`, `|`; `False`/prázdný string bez závorek, `:`/`-` prefix. Nezaměňuj se setterem `block.rightBrackets`. |
| `c_menu.ansi_center(s, width) -> str` | Centrovaný text se zachováním barev. |
| `c_menu.sanitizeToStr(val) -> str` | `None` na prázdný string, jinak převod na string. |
| `c_menu.sanitizeListFroProcess(lst)` | Historický název pomocné normalizace řádků; nový kód používá bloky. |

Úplné parametry formátovacích funkcí:

```python
c_menu.processList(lst, onlyOneColumn=False, spaceBetweenTexts=3,
                   rightTxBrackets="(", minWidth=0, linePrefix="",
                   lineColor=None, lineInverse=False)
c_menu.printBlok(title_items, subTitle_items, charObal="*", leftRightLength=3,
                 charSubtitle="-", eof=True, space_between_texts=3,
                 min_width=0, rightTxBrackets="(", outToList=None, lineColor=None)
printBlock(title_items, subTitle_items, charObal="*", leftRightLength=3,
           charSubtitle="-", eof=True, space_between_texts=3,
           min_width=0, rightTxBrackets="(", outToList=None)
```

`processList` přijímá blok, respektuje jeho barvu/inverzi, vrací řádky a viditelnou
šířku. Závorky bere z parametru; nadřazený `printBlok` předá případný override
z bloku. `printBlock` vrací výslednou vnější šířku, `outToList=list` přidá řádky
do listu místo tisku. `charObal=""` nebo `leftRightLength=0` vypne rámeček.
Znak `|` používá horní/dolní vodorovnou čáru; `charSubtitle=""` vypne odrážku.
Pro barvu s modulovým wrapperem použij `blockColor`; wrapper nemá parametr
`lineColor`, ten má jen statická metoda `printBlok`.

`run_refresh(c, first=False)` je interní část smyčky. Není to událost F5 a
volá se i při pohybu výběru. `callExitMenu(itm)` je interní sjednocení exit
hooku. `_print_getMenuList`, `__print`, `__getList`, `__regKeys` a pomocníky
`c_menu_item` začínající `_` nejsou doporučené override body. Pokud chybí
obecné chování, oprav framework a jeho testy; neduplikuj smyčku `run` v aplikaci.
Samotné `__repr__`/`__eq__` jsou diagnostické/porovnávací dundery, nikoli UI hooky.

## Ověření a vzory ze SysApps

Před změnou frameworku zkontroluj [MODULES.md](MODULES.md), [AGENTS.md](AGENTS.md)
a skutečného volajícího. Udržuj tuto referenci spolu s chováním. Ověření:

- `tests/test_c_menu_interrupt.py`: globální title, disabled/informační řádky,
  exit veto, Ctrl+C a klávesové sekvence včetně skutečného Ubuntu PTY.
- `tests/test_choice_processing.py`: processing odezva, stránkování, F3,
  stabilní data, F5 lifecycle a provider.
- `tests/test_terminal_table.py`: ANSI-aware sloupce a callbacky tabulek.
- `tests/test_menu_documentation.py`: spustitelné příklady reference a kontrakty
  předání dat/návratů, které předchozí text popisoval neúplně.

Příklady v konzumentovi SysApps (cesty relativně k jeho repozitáři):

| Soubor | Co hledat |
| --- | --- |
| `libs/app/menus/menuBoss.py` | Odvozené kořenové menu, vstupní hooky a aplikace. |
| `libs/app/menus/app_40_firewall/menu_rules.py` | `FirewallRuleEditorMenu`, draft na instanci, přestavění položek v `onShowMenu`, pole/validace/uložení. |
| `libs/app/menus/app_10_disk/menu.py` | `basicTitle`, sekce, obnovování inventury v `onShowMenu` při vestavěném F5. |
| `libs/app/scheduler_menu.py` | Strukturované záhlaví a stavové hodnoty z hooku. |
| `libs/app/menus/app_30_ssh/menu_admin_security.py` | `TerminalKey`, registrované stránkové akce nad `c_menu`; pro běžný nový výběrový seznam preferuj stránkovaný `select`. |

Referencí pro přesný podpis je tento framework. Starší aplikační ukázka může
mít překlep (`text=` místo `label=`, `mData` místo `_mData`) nebo popisovat starší
verzi; nekopíruj jej bez kontroly kontraktu.
