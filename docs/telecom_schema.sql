-- Структура data/telecom.db. Исполнять только в отдельной пустой БД.
PRAGMA foreign_keys=ON;
CREATE TABLE tariffs(
 id INTEGER PRIMARY KEY,
 name TEXT NOT NULL UNIQUE,
 speed_mbps INTEGER NOT NULL CHECK(speed_mbps>0),
 monthly_kopecks INTEGER NOT NULL CHECK(monthly_kopecks>0)
);
CREATE TABLE sites(
 id INTEGER PRIMARY KEY,
 code TEXT UNIQUE NOT NULL,
 sector TEXT NOT NULL
);
CREATE TABLE contracts(
 id INTEGER PRIMARY KEY,
 number TEXT UNIQUE NOT NULL,
 tariff_id INTEGER NOT NULL REFERENCES tariffs(id),
 site_id INTEGER NOT NULL REFERENCES sites(id),
 started_on TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('ACTIVE','SUSPENDED'))
);
CREATE TABLE charges(
 id INTEGER PRIMARY KEY,
 contract_id INTEGER NOT NULL REFERENCES contracts(id),
 period TEXT NOT NULL,
 amount_kopecks INTEGER NOT NULL CHECK(amount_kopecks>=0),
 UNIQUE(contract_id,period)
);
CREATE TABLE payments(
 id INTEGER PRIMARY KEY,
 contract_id INTEGER NOT NULL REFERENCES contracts(id),
 paid_on TEXT NOT NULL,
 amount_kopecks INTEGER NOT NULL CHECK(amount_kopecks>0)
);
CREATE TABLE tickets(
 id INTEGER PRIMARY KEY,
 contract_id INTEGER NOT NULL REFERENCES contracts(id),
 opened_on TEXT NOT NULL,
 category TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('OPEN','CLOSED')),
 closed_on TEXT,
 CHECK((closed_on IS NULL AND status='OPEN') OR
       (closed_on IS NOT NULL AND status='CLOSED' AND closed_on>=opened_on))
);
CREATE TABLE equipment(
 id INTEGER PRIMARY KEY,
 site_id INTEGER NOT NULL REFERENCES sites(id),
 asset_tag TEXT NOT NULL UNIQUE,
 kind TEXT NOT NULL,
 firmware TEXT NOT NULL,
 configured_on TEXT NOT NULL
);
CREATE TABLE links(
 id INTEGER PRIMARY KEY,
 node_a INTEGER NOT NULL REFERENCES equipment(id),
 node_b INTEGER NOT NULL REFERENCES equipment(id),
 capacity_mbps INTEGER NOT NULL CHECK(capacity_mbps>0),
 CHECK(node_a < node_b),
 UNIQUE(node_a,node_b)
);
CREATE INDEX payments_contract ON payments(contract_id,paid_on);
CREATE INDEX tickets_contract ON tickets(contract_id,opened_on);
CREATE INDEX equipment_site ON equipment(site_id);
