-- Выполняются для data/telecom.db. Сначала агрегируем две таблицы раздельно.
SELECT 'Договоры' AS entity,COUNT(*) AS n FROM contracts
UNION ALL SELECT 'Начисления',COUNT(*) FROM charges
UNION ALL SELECT 'Платежи',COUNT(*) FROM payments
UNION ALL SELECT 'Обращения',COUNT(*) FROM tickets
UNION ALL SELECT 'Оборудование',COUNT(*) FROM equipment;

WITH a AS (SELECT contract_id,SUM(amount_kopecks) AS billed FROM charges GROUP BY contract_id),
     p AS (SELECT contract_id,SUM(amount_kopecks) AS paid FROM payments GROUP BY contract_id)
SELECT c.number, t.name, s.code, COALESCE(a.billed,0)/100.0 AS charged_rub,
       COALESCE(p.paid,0)/100.0 AS paid_rub,
       (COALESCE(a.billed,0)-COALESCE(p.paid,0))/100.0 AS balance_rub
FROM contracts c JOIN tariffs t ON t.id=c.tariff_id JOIN sites s ON s.id=c.site_id
LEFT JOIN a ON a.contract_id=c.id LEFT JOIN p ON p.contract_id=c.id
WHERE c.number='TK-000025';

SELECT s.code,e.asset_tag,e.kind,e.firmware,e.configured_on
FROM sites s JOIN equipment e ON e.site_id=s.id WHERE s.id=1 ORDER BY e.id;

SELECT c.number,t.opened_on,t.category,t.status
FROM tickets t JOIN contracts c ON c.id=t.contract_id WHERE t.status='OPEN' ORDER BY t.id DESC;
PRAGMA integrity_check;
PRAGMA foreign_key_check;
