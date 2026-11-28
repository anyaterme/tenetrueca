const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('el aviso sigue la categoría final, la raíz y la sugerencia aceptada', () => {
  const script = fs.readFileSync(path.join(__dirname, '../../../static/js/publication_destination.js'), 'utf8');
  const events = {};
  const form = {
    elements: {category: {value: ''}, parent_category: {value: '2'}},
    addEventListener(event, fn) { events[event] = fn; },
    querySelector() { return accepted; },
  };
  const paragraph = {};
  let accepted = null;
  const notice = {dataset: {transferCategories: '2 21'}, closest: () => form, querySelector: () => paragraph};
  vm.runInNewContext(script, {document: {querySelectorAll: () => [notice]}});
  assert.equal(paragraph.hidden, false);
  form.elements.parent_category.value = '1';
  events['publication:category-changed']();
  assert.equal(paragraph.hidden, true);
  form.elements.category.value = '21';
  events.change();
  assert.equal(paragraph.hidden, false);
  accepted = {closest: () => ({querySelector: () => ({value: '3'})})};
  events.change();
  assert.equal(paragraph.hidden, true);
  accepted = null;
  events.change();
  assert.equal(paragraph.hidden, false);
});
