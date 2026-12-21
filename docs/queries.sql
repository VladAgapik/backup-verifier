-- Можно открыть data/monitor.db в любом просмотрщике SQLite и выполнить по одному.
-- 1. Результаты по каждому файлу последнего прохода.
SELECT s.name, c.id AS scan, f.file_path, r.status, r.zip_status, r.db_status, c.freshness, r.message
FROM source_scans c
JOIN backup_sources s ON s.id = c.source_id
LEFT JOIN verification_runs r ON r.scan_id = c.id
LEFT JOIN backup_files f ON f.id = r.file_id
WHERE c.id = (SELECT MAX(id) FROM source_scans WHERE source_id = s.id)
ORDER BY s.id, f.file_path;

-- 2. Причины уведомлений. У уведомления о сроке нет файла.
SELECT s.name, a.severity, a.run_id, a.message, a.created_at
FROM alerts a JOIN backup_sources s ON s.id = a.source_id
WHERE a.read_at IS NULL ORDER BY a.id DESC;

-- 3. Сравнение режимов с учётом пустых каталогов.
SELECT c.mode, COUNT(DISTINCT c.id) AS scans, COUNT(r.id) AS files
FROM source_scans c LEFT JOIN verification_runs r ON c.id = r.scan_id
GROUP BY c.mode;

-- 4. Целостность журнала и ссылок.
PRAGMA integrity_check;
PRAGMA foreign_key_check;
