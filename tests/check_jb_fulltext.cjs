// Optional parity check. Run the supplied JBCore class itself, not a JS rewrite.
// node tests/check_jb_fulltext.cjs path/to/JBFullTextTable.js
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const cases = require("./filter_examples.json");

// Only the jQuery surface used for reading cells, caching text and toggling a row.
const $ = element => element;
$.fn = {};
const context = { $, jQuery: $ };
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), context);
class Table extends context.c_fultextTable {
    _makeHeader() {}
    _makeSearchDiv() {}
    _makeInfoDiv() {}
    _makeHelp() {}
    showCounter() {}
    setError(error) { assert.equal(error, ""); }
}
function collection(items) {
    return {
        length: items.length,
        eq: i => items[i],
        each: fn => items.forEach((item, i) => fn.call(item, i)),
        filter(fn) { this.each(fn); }
    };
}
for (const test of cases) {
    const cells = collection(test.cells.map(value => ({text: () => value})));
    const row = {
        find: () => cells,
        attr(key, value) {
            if (value !== undefined) this[key] = value;
            return this[key];
        },
        toggle(visible) { this.visible = visible; }
    };
    const table = new Table({
        length: 1, prop: () => "TABLE", find: () => collection([row]), before() {}
    }, null, null, test.columns);
    table.inputElement = {val: () => test.query};
    table.inputRgxElement = {is: () => Boolean(test.regex)};
    table.onKeyUP();
    assert.equal(row.visible, test.js ?? test.match, test.query);
}
console.log(cases.length + " JBCore filter examples passed");
