-- Validate only opaque IDs for approved group assignments to the reporting
-- owner. Reports are observations and never grant access to a package.
SELECT COUNT(*)
FROM json_each(?) c
JOIN sync_shares t ON t.ticket=c.value
JOIN selected_submissions s ON s.id=t.ticket AND s.status='reviewed'
JOIN sync_groups g ON g.generation=t.generation
WHERE g.id IN (SELECT value FROM json_each(?))
  AND ? IN (SELECT value FROM json_each(g.agents))
  AND s.owner=g.publisher AND s.agents=g.agents
  AND t.name=s.name AND t.revision=s.revision
  AND s.name IN (SELECT value FROM json_each(g.skills))
  AND s.version='0.0.' || s.revision || '-sync.g' || t.generation
