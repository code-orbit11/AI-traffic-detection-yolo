/**
 * 7 类交通目标定义：颜色、中文名、英文别名
 * -----------------------------------------------------------
 * 为什么要做「别名表」：
 * 后端 data.yaml 里可能是 car / bicycle / person 这种英文名，
 * 也可能直接写「机动车 / 非机动车 / 行人」这种中文名。
 * 前端统一按别名归一到 7 个固定类别上，联调时不会因为命名不一致导致
 * 颜色、统计、图例全对不上——这是最容易在联调当天踩的坑之一。
 */
(function () {
  var DEFS = [
    {
      id: 0, zh: '机动车', en: 'vehicle', color: '#2563eb', alias: 'car',
      keys: ['机动车', '汽车', '车辆', 'car', 'vehicle', 'bus', 'truck', 'van', 'taxi', 'motor', 'automobile',
        // best.pt / data.yaml 的真实类名（完整精确别名，避免被 motor / vehicle 的包含匹配抢走）
        'Motor Vehicle']
    },
    {
      id: 1, zh: '非机动车', en: 'non-motor', color: '#7c3aed', alias: 'bike',
      keys: ['非机动车', '自行车', '电动车', '摩托', 'bicycle', 'bike', 'non-motor', 'nonmotor', 'non_motor',
        'cyclist', 'e-bike', 'ebike', 'motorcycle', 'scooter', 'motorbike', 'rider',
        // best.pt 真实类名：Non_motorized Vehicle（注意它也包含 motor、vehicle，必须靠完整别名/最长匹配命中）
        'Non_motorized Vehicle', 'Non-motorized vehicle', 'Non motorized vehicle']
    },
    {
      id: 2, zh: '行人', en: 'pedestrian', color: '#16a34a', alias: 'person',
      keys: ['行人', '人', 'pedestrian', 'person', 'people', 'walker', 'foot', 'human']
    },
    {
      id: 3, zh: '红灯', en: 'red light', color: '#dc2626', alias: 'red',
      keys: ['红灯', 'red', 'red_light', 'redlight', 'red light', 'stop', 'tl_red', 'traffic_light_red',
        'Traffic Light-Red Light']
    },
    {
      id: 4, zh: '黄灯', en: 'yellow light', color: '#f59e0b', alias: 'yellow',
      keys: ['黄灯', 'yellow', 'yellow_light', 'yellowlight', 'yellow light', 'amber', 'tl_yellow',
        'Traffic Light-Yellow Light']
    },
    {
      id: 5, zh: '绿灯', en: 'green light', color: '#0ea5e9', alias: 'green',
      keys: ['绿灯', 'green', 'green_light', 'greenlight', 'green light', 'go', 'tl_green',
        'Traffic Light-Green Light']
    },
    {
      id: 6, zh: '交通灯关闭', en: 'light off', color: '#64748b', alias: 'off',
      keys: ['交通灯关闭', '灯关闭', '关闭', 'off', 'light_off', 'traffic_light_off', 'dark', 'unlit', 'none',
        'Traffic Light-Off', 'Traffic Light Off']
    }
  ];

  var UNKNOWN_COLOR = '#0f766e';

  /**
   * 类名归一化：去首尾空格、转小写，并把 空格 / 下划线 / 连字符 统一成单个空格。
   * 这样 "Non_motorized Vehicle"、"non-motorized vehicle"、"non motorized vehicle"
   * 会归一成同一个名字 "non motorized vehicle"，别名表只需写一份即可。
   */
  function normalizeName(name) {
    return String(name == null ? '' : name).trim().toLowerCase()
      .replace(/[\s_\-]+/g, ' ')
      .trim();
  }

  /**
   * 把一个检测目标解析成固定的类别信息。
   * 优先级：class_name 别名精确匹配 > class_name 包含匹配 > class_id 兜底 > 未知类别
   * @param {{class_name?:string,class_id?:number,label?:string,name?:string}} det
   * @returns {{id:number,zh:string,en:string,color:string,known:boolean}}
   */
  function resolve(det) {
    var raw = normalizeName(det.class_name != null ? det.class_name : (det.label != null ? det.label : det.name));

    if (raw) {
      // 1. 精确匹配
      for (var i = 0; i < DEFS.length; i++) {
        var keys = DEFS[i].keys;
        for (var j = 0; j < keys.length; j++) {
          if (raw === normalizeName(keys[j])) {
            return attach(DEFS[i]);
          }
        }
      }
      // 2. 包含匹配（例如 "traffic light (red)" / "car_1"）：
      //    在所有类别中取「最长的命中 key」，而不是按类别顺序先到先得。
      //    原因："Non_motorized Vehicle" 同时包含 0 类的 motor / vehicle 和 1 类的 non motor，
      //    按顺序会被 0 类先命中；取最长命中则 "non motor"（9 字符）胜出，落到 1 类非机动车。
      var best = null;
      var bestLen = 0;
      for (var k = 0; k < DEFS.length; k++) {
        var ks = DEFS[k].keys;
        for (var m = 0; m < ks.length; m++) {
          var key = normalizeName(ks[m]);
          if (key.length >= 3 && key.length > bestLen && raw.indexOf(key) !== -1) {
            best = DEFS[k];
            bestLen = key.length;
          }
        }
      }
      if (best) return attach(best);
    }

    // 3. 用类别 id 兜底（顺序与 data.yaml 一致）
    var id = Number(det.class_id);
    if (!isNaN(id) && id >= 0 && id < DEFS.length) {
      return attach(DEFS[id]);
    }

    // 4. 未知类别：保留原名字，用中性色画框，不影响统计展示
    return {
      id: -1,
      zh: det.class_name || '未知目标',
      en: 'unknown',
      color: UNKNOWN_COLOR,
      known: false
    };
  }

  function attach(def) {
    return { id: def.id, zh: def.zh, en: def.en, color: def.color, known: true };
  }

  window.TrafficClasses = {
    list: DEFS,
    resolve: resolve,
    unknownColor: UNKNOWN_COLOR
  };
})();