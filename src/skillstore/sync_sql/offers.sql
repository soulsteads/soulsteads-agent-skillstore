SELECT s.id, s.name, s.version, s.digest, s.revision
FROM sync_shares t JOIN selected_submissions s ON s.id=t.ticket
WHERE t.generation=? AND s.owner=? AND s.agents=?
  AND t.name=s.name AND t.revision=s.revision AND s.status='reviewed'
  AND s.version='0.0.' || s.revision || '-sync.g' || t.generation
  AND s.name IN (SELECT value FROM json_each(?))
  AND t.revision=(
      SELECT MAX(t2.revision) FROM sync_shares t2 JOIN selected_submissions s2 ON t2.ticket=s2.id
      WHERE t2.generation=t.generation AND t2.name=t.name AND s2.status='reviewed'
  )
ORDER BY s.name
