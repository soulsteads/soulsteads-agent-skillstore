WITH shares AS (
    SELECT t.name, t.revision, s.status, s.id
    FROM sync_shares t JOIN selected_submissions s ON s.id=t.ticket
    WHERE t.generation=? AND s.owner=? AND s.agents=?
        AND t.name=s.name AND t.revision=s.revision
        AND s.version='0.0.' || s.revision || '-sync.g' || t.generation
), latest AS (
    SELECT name, MAX(revision) AS submitted,
        MAX(CASE WHEN status='reviewed' THEN revision END) AS approved
    FROM shares GROUP BY name
)
SELECT l.name, l.submitted, current.status, l.approved, approved.id AS approved_id
FROM latest l
JOIN shares current ON current.name=l.name AND current.revision=l.submitted
LEFT JOIN shares approved ON approved.name=l.name AND approved.revision=l.approved
ORDER BY l.name
