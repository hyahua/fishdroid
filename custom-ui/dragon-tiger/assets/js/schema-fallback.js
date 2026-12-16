/* 内置兜底：GET /api/config 未返回 schema/groups 时使用
   （离线演示、file:// 双击打开、老版本后端）。
   后端返回 schema 时一律以后端为准，见 api.normalizeConfig。
   数据来自同目录 schema-data.js（由 _build/build_ui_guides.py 从 assets/data/schema.json 生成）。 */
(function (global) {
  'use strict';
  var d = global.SCHEMA_DATA || { schema: {}, groups: [], enums: {} };
  global.SCHEMA_FALLBACK = {
    schema: d.schema || {},
    groups: d.groups || [],
    enums: d.enums || {}
  };
})(window);
