WITH registered AS (SELECT value AS owner FROM json_each(?)),
backups AS (
    SELECT owner, COUNT(DISTINCT name) AS skills, COUNT(*) AS revisions, MAX(saved_at) AS last_saved
    FROM revisions WHERE owner > ? GROUP BY owner
),
assigned AS ({assigned}),
reports AS ({reports}),
directory AS (
    SELECT owner FROM registered UNION SELECT owner FROM backups
    UNION SELECT owner FROM assigned UNION SELECT owner FROM reports
)
SELECT directory.owner, registered.owner IS NOT NULL AS registered,
    COALESCE(skills, 0) AS skills, COALESCE(revisions, 0) AS revisions, last_saved,
    COALESCE(assignments, 0) AS assigned, reported_at, summary
FROM directory LEFT JOIN registered USING (owner) LEFT JOIN backups USING (owner)
LEFT JOIN assigned USING (owner) LEFT JOIN reports USING (owner)
WHERE directory.owner > ? ORDER BY directory.owner LIMIT ?
