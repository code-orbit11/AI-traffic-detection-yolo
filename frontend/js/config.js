/**
 * 全局前端配置
 * -----------------------------------------------------------
 * 说明：
 * 1) 与后端同域部署（Flask 直接托管本目录）时，API_BASE 留空即可；
 * 2) 前后端分离、各自起端口时，把 API_BASE 改成后端地址，例如 http://127.0.0.1:5000
 *    也可以不改代码，直接在地址栏传参覆盖：index.html?api=http://127.0.0.1:5000
 * 3) UPLOAD_FIELD 必须与后端 request.files.get('image') 的字段名保持一致。
 */
(function () {
  // 支持 ?api=xxx 临时覆盖，方便联调时切环境
  var override = new URLSearchParams(location.search).get('api');

  window.APP_CONFIG = {
    API_BASE: override !== null ? override.replace(/\/+$/, '') : '',

    // 接口路径（如后端改了路由，只改这里）
    DETECT_PATH: '/api/detect',
    VIDEO_DETECT_PATH: '/api/detect_video',
    VIDEO_HISTORY_PATH: '/api/video/history',
    VIDEO_RECORD_PATH: '/api/videos',
    HISTORY_PATH: '/api/history',
    RECORD_PATH: '/api/records',
    HEALTH_PATH: '/api/health',

    // 上传字段名
    UPLOAD_FIELD: 'image',
    VIDEO_FIELD: 'video',

    // 前端校验（后端仍应重复校验，前端校验只是为了少一次无效请求）
    MAX_SIZE_MB: 10,
    ACCEPT_MIME: ['image/jpeg', 'image/png', 'image/webp', 'image/bmp'],
    ACCEPT_EXT: ['.jpg', '.jpeg', '.png', '.webp', '.bmp'],

    // 视频抽帧
    MAX_VIDEO_MB: 200,
    VIDEO_ACCEPT_MIME: [
      'video/mp4',
      'video/x-msvideo',
      'video/quicktime',
      'video/webm',
      'video/x-matroska',
      'video/x-m4v',
      'video/mpeg'
    ],
    VIDEO_ACCEPT_EXT: ['.mp4', '.avi', '.mov', '.mkv', '.webm', '.m4v', '.mpg', '.mpeg'],
    VIDEO_SAMPLE_FPS: 1,        // 默认每秒抽 1 帧
    VIDEO_MAX_FRAMES: 30,       // 默认最多检测 30 帧
    VIDEO_TIMEOUT: 300000,      // 视频要抽帧逐张推理，超时给到 5 分钟

    // 展示参数
    DEFAULT_THRESHOLD: 0.25,   // 初始置信度阈值
    HISTORY_LIMIT: 10,         // 历史记录条数（分工要求：最近 10 条）
    VIDEO_HISTORY_LIMIT: 5,    // 最近视频检测条数
    REQUEST_TIMEOUT: 60000     // 推理超时（毫秒），首次推理含 warmup 可能偏慢
  };
})();
