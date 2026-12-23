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
