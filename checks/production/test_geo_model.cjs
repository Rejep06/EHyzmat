const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const model = require(path.join(process.env.HYZMAT_GEO_JS, 'model.js'))

test('coordinates parse decimal comma and whitespace', () => {
  assert.deepEqual(model.parseCoordinate(' 37,96 ', '58.38'), { latitude: 37.96, longitude: 58.38 })
})
test('blank coordinates are not zero', () => assert.equal(model.parseCoordinate('', ''), null))
test('reject NaN, Infinity, exponent and code', () => {
  for (const value of ['NaN', 'Infinity', '3.8e1', '<script>', '38;alert(1)', '38.1.2']) {
    assert.equal(model.parseCoordinate(value, '58.38'), null)
  }
})
test('reject coordinates outside coarse TM box and reversed coordinate order', () => {
  for (const pair of [['34','58'], ['44','58'], ['38','51'], ['38','68'], ['58.38','37.96']]) {
    assert.equal(model.parseCoordinate(...pair), null)
  }
})
test('projection round trip at several zoom levels', () => {
  for (const point of Object.values(model.cityViews)) for (const zoom of [5, 12, 18]) {
    const actual = model.fromWorldPixel(...model.worldPixel(point, zoom), zoom)
    assert.ok(Math.abs(actual.latitude - point.latitude) < 1e-9)
    assert.ok(Math.abs(actual.longitude - point.longitude) < 1e-9)
  }
})
test('fit cities into viewport', () => {
  const points = Object.values(model.cityViews)
  const fit = model.fitCoordinates(points)
  assert.ok(fit && fit.zoom >= 5 && fit.zoom <= 17)
  const pixels = points.map(point => model.worldPixel(point, fit.zoom))
  assert.ok(Math.abs(pixels[0][0] - pixels[1][0]) < model.MAP_WIDTH)
  assert.ok(Math.abs(pixels[0][1] - pixels[1][1]) < model.MAP_HEIGHT)
})
test('empty or nonfinite route geometry cannot fit', () => {
  assert.equal(model.fitCoordinates([]), null)
  assert.equal(model.fitCoordinates([{ latitude: NaN, longitude: 58 }]), null)
})
test('large allowed geometry does not overflow call stack', () => {
  assert.ok(model.fitCoordinates(Array.from({ length: 100000 }, (_, i) => ({ latitude: 38 + i / 1000000, longitude: 58 }))))
})
test('only same origin tile templates accepted', () => {
  const valid = '/maps/tiles/{z}/{x}/{y}.png'
  assert.equal(model.tileUrl(valid, 3, 4, 2), '/maps/tiles/3/4/2.png')
  for (const invalid of ['https://tile.openstreetmap.org/{z}/{x}/{y}.png', '//evil.test/x', 'javascript:alert(1)', '']) {
    assert.equal(model.tileUrl(invalid, 3, 4, 2), null)
  }
})
test('tile indexes and zoom must be within bounds', () => {
  const template = '/maps/tiles/{z}/{x}/{y}.png'
  for (const args of [[20,0,0], [3,8,0], [3,-1,0], [3,0,-1], [3,1.5,0], [NaN,0,0]]) {
    assert.equal(model.tileUrl(template, ...args), null)
  }
})
