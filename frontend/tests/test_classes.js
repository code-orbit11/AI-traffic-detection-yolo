/**
 * classes.js 类别解析回归测试（零依赖、无框架）
 * -----------------------------------------------------------
 * 运行：node frontend/tests/test_classes.js
 * 或：  cd frontend && node tests/test_classes.js
 *
 * 重点防回归：best.pt（data.yaml）的 7 个真实类名必须逐一解析到正确的 id。
 * 之前 "Non_motorized Vehicle" 因包含匹配按类别顺序先命中 0 类的 "motor"，
 * 被画成机动车，统计也跟着错。这里故意不传 class_id，只给 class_name，
 * 确保测的是"按名字解析"这条路径，而不是被 class_id 兜底掩盖。
 */
'use strict';

const path = require('path');

// classes.js 是浏览器 IIFE（挂在 window.TrafficClasses 上），Node 里给个 window 兜底
global.window = global;
require(path.join(__dirname, '..', 'js', 'classes.js'));

const TC = window.TrafficClasses;

let passed = 0;
let failed = 0;

function check(title, det, expectId, expectZh) {
  const r = TC.resolve(det);
  const ok = r.id === expectId && r.zh === expectZh;
  if (ok) {
    passed++;
    console.log('  PASS  ' + title + '  ->  id=' + r.id + ' ' + r.zh + ' ' + r.color);
  } else {
    failed++;
    console.log('  FAIL  ' + title + '  ->  实际 id=' + r.id + ' ' + r.zh +
      '，期望 id=' + expectId + ' ' + expectZh);
  }
}

console.log('== 1. best.pt 的 7 个真实类名（只给 class_name，不给 class_id） ==');
const REAL = [
  ['Motor Vehicle', 0, '机动车'],
  ['Non_motorized Vehicle', 1, '非机动车'],
  ['Pedestrian', 2, '行人'],
  ['Traffic Light-Red Light', 3, '红灯'],
  ['Traffic Light-Yellow Light', 4, '黄灯'],
  ['Traffic Light-Green Light', 5, '绿灯'],
  ['Traffic Light-Off', 6, '交通灯关闭']
];
REAL.forEach(function (c) {
  check(c[0], { class_name: c[0] }, c[1], c[2]);
});

console.log('== 2. 同义写法 / 大小写 / 分隔符变体 ==');
check('non_motorized vehicle（全小写）', { class_name: 'non_motorized vehicle' }, 1, '非机动车');
check('non-motorized vehicle（连字符）', { class_name: 'non-motorized vehicle' }, 1, '非机动车');
check('Non Motorized Vehicle（空格）', { class_name: 'Non Motorized Vehicle' }, 1, '非机动车');
check('traffic light - red light（两侧空格）', { class_name: 'traffic light - red light' }, 3, '红灯');
check('traffic light off（无连字符）', { class_name: 'traffic light off' }, 6, '交通灯关闭');
check('MOTOR VEHICLE（全大写）', { class_name: 'MOTOR VEHICLE' }, 0, '机动车');

console.log('== 3. 原有中文/英文别名与包含匹配不回归 ==');
check('机动车', { class_name: '机动车' }, 0, '机动车');
check('非机动车', { class_name: '非机动车' }, 1, '非机动车');
check('行人', { class_name: '行人' }, 2, '行人');
check('红灯', { class_name: '红灯' }, 3, '红灯');
check('car', { class_name: 'car' }, 0, '机动车');
check('car_1（包含匹配）', { class_name: 'car_1' }, 0, '机动车');
check('traffic light (red)（包含匹配）', { class_name: 'traffic light (red)' }, 3, '红灯');
check('bicycle', { class_name: 'bicycle' }, 1, '非机动车');
check('pedestrian', { class_name: 'pedestrian' }, 2, '行人');

console.log('== 4. 兜底逻辑 ==');
check('未知英文名 + class_id=4', { class_name: 'mystery_obj', class_id: 4 }, 4, '黄灯');
check('未知名字且无 class_id', { class_name: 'mystery_obj' }, -1, 'mystery_obj');

console.log('');
console.log('结果：通过 ' + passed + ' 项，失败 ' + failed + ' 项');
process.exit(failed ? 1 : 0);