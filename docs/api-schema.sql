-- 日语字幕工具 · SQLite 结构与样例（导出 2026-12-05）
-- schema_version = 2
-- 位置：%USERPROFILE%\.subtitle_tool\subtitle.db（WAL 模式）
--
-- ⚠️ 本文件只含结构与行数，**不含真实数据**：真实库里 kv.deepseek_key 与访问口令是明文。
-- ⚠️ 所有以「音频/目录绝对路径」为主键的列（works.folder / history.audio / playlist.audio /
--    library_roots.path / playback_progress.audio）是 Windows 绝对路径（UNC 或 A: 盘）。
--    移植到 iOS 时**不要照抄这个设计**：改用「服务器基准 URL + 相对路径」，否则换服务器即全废。
--
-- 行数（2026-12-05 实测）：{"works": 64, "library_roots": 13, "history": 1097, "playlist": 3480, "playback_progress": 4, "collections": 0, "collection_items": 0, "kv": 5}

CREATE TABLE collection_items (id INTEGER PRIMARY KEY AUTOINCREMENT, collection_id INTEGER NOT NULL, audio TEXT NOT NULL, sort INTEGER DEFAULT 0);
CREATE TABLE collections (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created TEXT, sort INTEGER DEFAULT 0);
CREATE TABLE history (audio TEXT PRIMARY KEY, title TEXT, srt TEXT, mp4 TEXT, mkv TEXT, mp3 TEXT, date TEXT, layout TEXT DEFAULT '', outputs TEXT DEFAULT '');
CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE library_roots (path TEXT PRIMARY KEY, name TEXT DEFAULT '', collapsed INTEGER DEFAULT 0, sort INTEGER DEFAULT 0, created TEXT);
CREATE TABLE playback_progress (audio TEXT PRIMARY KEY, position REAL DEFAULT 0, duration REAL DEFAULT 0, updated TEXT DEFAULT '');
CREATE TABLE playlist (audio TEXT PRIMARY KEY, srt TEXT, cover TEXT DEFAULT '', starred INTEGER DEFAULT 0);
CREATE TABLE sqlite_sequence(name,seq);
CREATE TABLE works (id INTEGER PRIMARY KEY AUTOINCREMENT, folder TEXT NOT NULL UNIQUE, root TEXT DEFAULT '', name TEXT DEFAULT '', cover TEXT DEFAULT '', starred INTEGER DEFAULT 0, sort INTEGER DEFAULT 0, created TEXT, updated TEXT);
CREATE INDEX idx_ci_coll ON collection_items(collection_id);
CREATE INDEX idx_works_root ON works(root);

-- ---------------------------------------------------------------
-- 样例（脱敏：路径已改写成 <SERVER>/<...>，kv 内容不含真实值）
-- ---------------------------------------------------------------
-- works        : id, folder, root, name, cover, starred, sort, created, updated
--   (3, '<SERVER>\CircleB\RJ000001…', '<SERVER>\CircleB', 'RJ000001…', '<SERVER>\…\RJ000001_img_smp3.jpg', 0, 1, '2026-09-12 13:52:04', '2026-11-19 17:41:04')
-- history      : audio, title, srt, mp4, mkv, mp3, date, layout, outputs
--   ('<SERVER>\CircleC\RJ000002\02_本編(MP3)\05-3_….mp3', '01_示例音频轨道',
--    '<SERVER>\…\05-3_甘えたいキリの囁き、添い寝.srt', '<SERVER>\…\01_示例音频轨道_日中双语.mp4',
--    '', '', '2026-08-27 21:20:17', '', '[]')
-- playlist     : audio, srt, cover, starred
-- playback_progress : audio, position(秒,f REAL), duration(秒,F REAL), updated
-- kv           : key, value（settings 为整份 JSON；另有 deepseek_key / library_root / schema_version）
--   ⚠️ settings 里含 access_password / access_secret，属敏感项，客户端不应读取
