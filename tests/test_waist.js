// Run with node --test tests/test_waist.js
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = {
  $: () => ({}),
  document: {
    querySelectorAll: () => [],
    createElement: () => ({ getContext: () => ({
      drawImage(img) { this.data = img.data; },
      getImageData() { return this; }
    }) })
  }
};
vm.runInNewContext(fs.readFileSync(__dirname + '/../app/static/pictures.js', 'utf8'), context);

function part(category, rectangles, cm, measuredLength = false) {
  const img = { naturalWidth: 192, naturalHeight: 192, src: JSON.stringify(rectangles),
                classList: { contains: () => false }, data: new Uint8Array(192*192*4) };
  for (const [x,y,w,h] of rectangles) {
    for (let j=y; j<y+h; j++)
      for (let i=x; i<x+w; i++) img.data[(192*j+i)*4+3] = 255;
  }
  return { category, cm, measuredLength, shape: context.silhouette(img), slot: { style: {} } };
}

function box(p) {
  const [x,y,w,h] = p.slot.style.cssText.split(';').map(s => parseFloat(s.split(':')[1]));
  return { x:x*3, y:y*4, w:w*3, h:h*4 };
}

function close(a,b) { assert.ok(Math.abs(a-b) < .001, a+' != '+b); }

for (const [topCm,bottomCm,measured] of [[undefined,undefined,false], [54,79,false],
                                         [60,79,true], [60,84,true]]) {
  test('align asymmetric hem and flared waistband at lengths '+[topCm ?? 'auto',bottomCm ?? 'auto'], () => {
    // 80px torso with uneven sleeves, 60px waistband above a 160px skirt.
    const top = part('top', [[10,30,160,20],[30,30,80,120],[150,40,20,110],[10,138,160,1]], topCm, measured);
    const bottom = part('bottom', [[80,5,60,15],[10,20,160,145]], bottomCm, bottomCm === 84);
    context.arrangeLook([top,bottom,part('bag', [[10,10,40,40]])]);
    const a = box(top), b = box(bottom);
    close(a.x+a.w*20/160, b.x+b.w*70/160);
    close(a.x+a.w*100/160, b.x+b.w*130/160);
    close(a.w/a.h, 160/120);
    close(b.w/b.h, 1);
    assert.ok(b.y > a.y+a.h);
    for (const p of [a,b]) assert.ok(p.x >= 0 && p.x+p.w <= 192 && p.y+p.h <= 400);
  });
}

test('skirt lengths retain their scale and shoes stay anchored', () => {
  const layouts = [42,84,102].map(cm => {
    const top = part('top', [[15,14,130,120]]);
    const bottom = part('bottom', [[12,4,80,180]], cm, cm === 84);
    const shoes = part('shoes', [[5,5,120,40]]);
    context.arrangeLook([top,bottom,shoes]);
    close(box(top).w, box(bottom).w);
    close(box(bottom).y-box(top).y-box(top).h, 6);
    return [box(bottom).h, box(shoes).y];
  });
  close(layouts[1][0], 2*layouts[0][0]);
  assert.ok(layouts[2][0] > layouts[1][0]);
  close(layouts[0][1], layouts[2][1]);
});

test('a measured top sets the scale when bottom length is estimated', () => {
  const top = part('top', [[10,10,80,100]], 50, true);
  const bottom = part('bottom', [[40,20,80,150]], 100);
  context.arrangeLook([top,bottom]);
  close(box(top).h, 50*1.94);
  close(box(top).w, box(bottom).w);
});
