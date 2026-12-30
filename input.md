# Změny rozhraní input.py

## 3.8.0

- `select_item` přijímá za `still` volitelný text `atRight`.
- `select` přijímá za `filterMatch` parametr `filterScope`. Výchozí `FilterScope.FULL` zahrne hodnotu vpravo. `FilterScope.BODY` ji vynechá.
- [Příklady rozsahů F3](c_menu.md#rozsah-f3) a [výběr veřejných sloupců](table.md#sloupce-pro-f3).

## 3.7.0

- Stránkovaný výběr používá společný fulltext `c_menu` a přijímá vlastní funkci `filterMatch`.
