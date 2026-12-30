# Terminálové tabulky v JBLibs

Zpět na [mapu modulů a kontraktů](MODULES.md).

## Výběr rozhraní

| Potřeba | Rozhraní | Výsledek |
|---|---|---|
| Vybrat objekt z řádku tabulky | `render_table_rows()` a [`c_menu_item`](c_menu.md) | Seznam řádků a maximální viditelná šířka. Volba, callback a původní objekt patří do položky menu. |
| Vytisknout tabulku | `render_table()` | Text a maximální viditelná šířka. Text vznikne spojením stejných řádků. |
| Obarvit některé celé řádky výpisu | `render_table_rows()` a `term.text_color()` | Řádky lze obarvit podle jejich stavu a pak je vytisknout. |
| Ukázat dvojice popisek a hodnota v hlavičce menu | [`c_menu_block_items`](c_menu.md) | Blok hlavičky nebo detailu objektu. |

První řádek tabulky je záhlaví. Další odpovídají vstupním datům ve stejném
pořadí. Obě varianty používají jeden renderer. Šířka se měří v terminálových
sloupcích včetně oddělovačů. ANSI barvy šířku nemění.

## Pořadí položek v menu

1. Do `title` a `subTitle` dej název obrazovky a kontext, třeba hostitele.
2. Sestav data pro celý seznam. Hlavičku i řádky získej jedním voláním
   `render_table_rows()`, aby měly sloupce stejnou šířku i při listování.
3. První řádek vlož do těla menu jako `c_menu_item(heading)` bez volby.
   Hned za ním následují data. Zkratky zarovná samo menu.
4. Pod řádky přidej případnou krátkou legendu, sekci voleb a akce.
   Delší vysvětlivky otevři vlastní volbou. Ověř i seznam bez dat.

## Data a sloupce

Řádek může být slovník nebo sekvence hodnot. U slovníku klíč sloupce vybírá
hodnotu. U sekvence číselný klíč určuje index, pojmenovaný klíč použije pořadí
sloupce. Aplikace načítá popisky z vlastního `lng` přes `loadLng()`.

Sloupce definuj pomocí `TableField`. Zkrácený zápis má pořadí
`[hlavička, formát, on_done, max_width, align]`. Kromě hlavičky lze položky na
konci vynechat. Formát `raw` převede hodnotu na text a `int` na celé číslo.
Formát `num|2` nebo `num(2)` vypíše dvě desetinná místa. Lze použít i vlastní
funkci `formatter(raw) -> str`.

Callback `on_done(raw, formatted) -> str` dostane původní i formátovanou
hodnotu. Použij ho například k obarvení stavu. `max_width` omezí hlavičku
i data a při ořezu doplní výpustku. `align="right"` zarovná vpravo například
velikost či port. Výchozí zarovnání je vlevo.

## Sloupce pro F3

`render_table_rows(..., search_columns=["cn", "ip"])` zobrazí všechny
definované sloupce, ale do [hledání F3](c_menu.md#rozsah-f3) zařadí jen CN a IP.
Lze zadat název pole z `fields` nebo pozici **ve výstupu od nuly**, stejně jako
u `columns` v JBCore. Číslo označuje pozici i při změně pořadí zdrojových polí.
Upřednostni stabilní jména, pokud se pořadí může změnit.

```python
from libs.JBLibs.table import TableField, render_table_rows

fields = {"cn": TableField("CN", max_width=8), "state": ["Stav"], "ip": ["IP"]}
heading, line = render_table_rows(
    [["new21_dalas_ap1", "Online", "192.0.2.10"]], fields,
    search_columns=["cn", "ip"],
).rows
assert line.search_text == "new21_dalas_ap1 192.0.2.10"
```

Vynechaný parametr nebo `None` zachová všechny formátované buňky i oddělovače.
Při výběru sloupců se každá zvolená buňka použije jednou v pořadí tabulky,
spojená s další mezerou. `[]` vyřadí všechny buňky, v režimu FULL lze stále
hledat v `atRight`. Chybné jméno či pozice vyvolá `ValueError`.

Do položky menu předej přímo `line`. Převod na běžný řetězec ztratí informaci
o rozsahu a plném textu. Hledá se až po formátování a `on_done`, před ořezem,
bez barev. Výběr sloupců neskrývá údaje na obrazovce. Citlivé hodnoty do
řádku vůbec nevkládej nebo je maskuj už při formátování.

## Výběr v `c_menu` a textový výpis

```python
from libs.JBLibs.c_menu import c_menu_item, onSelReturn
from libs.JBLibs.table import TableField, render_table, render_table_rows
from libs.JBLibs.term import en_color, text_color


def color_state(raw: object, formatted: str) -> str:
    return text_color(formatted, en_color.BRIGHT_GREEN) if raw == "Běží" else formatted


def open_instance(item: c_menu_item) -> onSelReturn:
    return onSelReturn(ok=f"Vybraná instance {item.data}")


instances = [
    ("01", "node_a", {"name": "Instance A", "state": "Běží", "port": 1880}),
    ("02", "node_b", {"name": "Instance B", "state": "Zastavena", "port": 21880}),
]
fields = {
    "name": TableField("Název", max_width=30),
    "state": TableField("Stav", on_done=color_state),
    "port": TableField("Port", "int", align="right"),
}
data = [record for _, _, record in instances]

lines, width = render_table_rows(data, fields)
heading, *rows = lines
items = [c_menu_item(heading)]
for (choice, username, _), row in zip(instances, rows, strict=True):
    items.append(c_menu_item(row, choice, open_instance, data=username))

text, print_width = render_table(data, fields)
assert width == print_width
print(text)
```

Menu používá datový objekt a zkratku ze vstupního záznamu. Z formátovaného
popisku se identita objektu neurčuje. Položku bez volby vytvoř pomocí
`c_menu_item(row)`, například pro systémový oddíl nebo informativní zařízení.

## Stránkovaná tabulka

Výstupní řádky jsou řetězce. Předej řádek přímo do select_item, aby F3 našlo
i text za výpustkou. RenderedTableRow.search_text obsahuje zformátované buňky před
zkrácením, po on_done a bez barev. Do výsledku nevkládej citlivé údaje ani
do sloupce s max_width. render_table() pro tisk vrací jen viditelný text.

Od JBLibs 1.3.2 nastav `still=True` na každé položce, kterou má
[`select()`](c_menu.md#výběr-stránkování-filtr-a-checkboxy) ponechat na všech
stránkách. Pořadí určuje seznam. F3 i velikost stránky se týkají jen
pohyblivých řádků. Pro běžnou akci s callbackem použij přímo `c_menu`.
Výběrový dialog vrací zvolenou položku, její akci vyhodnotí volající.

```text
           Alias          | Host
      13 - Praha          | praha.example
      14 - Brno           | brno.example
           … další řádky …
           ..........: Volby :..........
       n - Přidat profil

Stránka 2/3    13–24 z 35    Home  PgUp  PgDn  End
F3 filtr    F5 obnovit
```

```python
from libs.JBLibs.c_menu import c_menu_item, c_menu_title_label
from libs.JBLibs.input import select, select_item
from libs.JBLibs.table import TableField, render_table_rows
from libs.JBLibs.term import en_color, text_color

profiles = [{"alias": f"Profil {n}", "host": f"server-{n}.example"}
            for n in range(1, 36)]


def profile_items() -> list[select_item | c_menu_item]:
    fields = {"alias": TableField("Alias", max_width=24),
              "host": TableField("Host", max_width=32)}
    heading, *rows = render_table_rows(profiles, fields).rows
    items: list[select_item | c_menu_item] = [
        c_menu_item(text_color(heading, en_color.BRIGHT_CYAN), still=True),
    ]
    for number, (row, profile) in enumerate(zip(rows, profiles, strict=True), 1):
        items.append(select_item(row, str(number), data=profile))
    items.append(c_menu_title_label("Volby", still=True))
    items.append(select_item("Přidat profil", "n", still=True))
    return items


def choose_profile() -> dict[str, str] | str | None:
    result = select(None, profile_items(), title="SSH profily",
                    itemsOnPage=12, refreshItems=profile_items)
    if result.item is None:
        return None
    if result.item.choice == "n":
        return "add"
    return result.item.data
```

Při F5 sestav celý seznam ze stejného aktuálního snímku. V aplikaci načti
popisky z `lng`. Při ověření projdi první i poslední stránku, filtr s nulou
výsledků, akci `n`, zrušení Esc a návrat původního objektu při shodě popisků.

`TableField.max_width` omezí jeden sloupec. Volitelné `max_width` na `render_table_rows()` i `render_table()` omezí celou tabulku včetně oddělovačů. Například `max_width=110` krátí nejprve nejširší sloupce a ponechá krátkým jejich přirozenou šířku. V menu odečti z šířky terminálu místo pro kurzor a číslo volby. Do výsledku `max_row_width` se vždy vrací skutečná šířka. Vyhledávání vidí zformátovaný text před oběma limity.
