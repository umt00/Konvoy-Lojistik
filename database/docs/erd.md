# ERD: FTL Platformu (otomatik üretildi)

> Kaynak: `ftl` veritabanının katalog görünümleri, 25 migration uygulanmış.
> Bu dosyayı elle düzenleme. Yeniden üret: `scripts/generate_erd.py`.
> Tarayıcıda görmek için: `erd.html` dosyasını aç.

Okuma rehberi: `||--o{` = bir kayda (|) karşılık sıfır veya çok kayıt (o{). `|o--o{` = üst kayıt isteğe bağlı. `PK` birincil, `FK` yabancı, `UK` benzersiz anahtar, `"null"` boş olabilir. Tip adlarındaki `_` boyut ayracıdır (`nvarchar_200`, `decimal_18_2`). `ss_*` snapshot kolonları tek satırda gösterilir.

Çizimden çıkarılanlar (tüm tablolarda tekrar eder): `tenant_id` → `tenants` ve `created_by` → `users`. Hepsi aşağıdaki tabloda var.

```mermaid
erDiagram
    users ||--o{ account_tokens : user_id
    users |o--o{ audit_log : actor_user_id
    provinces ||--o{ districts : province_code
    transport_jobs |o--o{ expenses : job_id
    vehicles ||--o{ expenses : vehicle_id
    invoices ||--o{ invoice_items : invoice_id
    transport_jobs ||--o{ invoice_items : job_id
    transport_notes ||--o{ invoice_items : transport_note_id
    transport_notes ||--o{ invoice_items : transport_note_id
    parties ||--o{ invoices : customer_id
    invoices |o--o{ ledger_entries : invoice_id
    invoices |o--o{ ledger_entries : invoice_id
    parties ||--o{ ledger_entries : party_id
    ledger_entries |o--o{ ledger_entries : reversal_of_id
    users ||--o{ login_codes : user_id
    districts |o--o{ parties : province_code
    provinces |o--o{ parties : province_code
    parties |o--o{ transport_jobs : customer_id
    drivers |o--o{ transport_jobs : driver_id
    parties |o--o{ transport_jobs : receiver_id
    parties |o--o{ transport_jobs : shipper_id
    vehicles |o--o{ transport_jobs : vehicle_id
    transport_notes ||--o{ transport_note_events : note_id
    users ||--o{ transport_note_events : user_id
    users |o--o{ transport_notes : cancelled_by
    users ||--o{ transport_notes : issued_by
    transport_jobs ||--o{ transport_notes : job_id
    users |o--o{ transport_notes : last_printed_by
    note_series ||--o{ transport_notes : series_id
    note_series ||--o{ transport_notes : series_id
    roles ||--o{ users : role
    account_tokens {
        bigint id PK
        bigint tenant_id FK
        bigint user_id FK
        nvarchar_20 purpose
        char_64 token_hash
        datetime2 expires_at
        datetime2 consumed_at "null"
        datetime2 created_at
        bigint created_by FK "null"
    }
    audit_log {
        bigint id PK
        bigint tenant_id FK
        datetime2 occurred_at
        bigint actor_user_id FK "null"
        nvarchar_254 actor_email "null"
        nvarchar_150 actor_name "null"
        nvarchar_50 action
        nvarchar_50 entity_type
        bigint entity_id "null"
        nvarchar_max changes "null"
        nvarchar_64 request_id "null"
        nvarchar_45 ip "null"
    }
    districts {
        smallint id PK
        tinyint province_code FK
        nvarchar_40 name
    }
    document_counters {
        bigint tenant_id PK,FK
        nvarchar_20 counter_type PK
        smallint year PK
        int next_value
    }
    drivers {
        bigint id PK
        bigint tenant_id FK
        nvarchar_150 full_name
        nvarchar_11 identity_number "null"
        nvarchar_30 phone "null"
        bit is_active
        datetime2 created_at
        bigint created_by FK "null"
    }
    expenses {
        bigint id PK
        bigint tenant_id FK
        bigint vehicle_id FK
        bigint job_id FK "null"
        nvarchar_20 expense_type
        decimal_18_2 amount
        char_3 currency
        date expense_date
        nvarchar_100 document_reference "null"
        nvarchar_500 description "null"
        bit is_cancelled
        datetime2 created_at
        bigint created_by FK "null"
    }
    invoice_items {
        bigint id PK
        bigint tenant_id FK
        bigint invoice_id FK
        bigint transport_note_id FK
        bigint job_id FK
        decimal_18_2 line_total
        bit is_active
        datetime2 created_at
        bigint created_by FK "null"
        snapshot ss_columns "4 frozen ss_* columns"
    }
    invoices {
        bigint id PK
        bigint tenant_id FK
        bigint customer_id FK
        nvarchar_30 invoice_number
        nvarchar_30 external_invoice_number "null"
        date invoice_date
        date period_start "null"
        date period_end "null"
        char_3 currency
        decimal_18_2 subtotal
        decimal_5_4 vat_rate
        decimal_18_2 vat_amount
        decimal_5_4 withholding_rate
        decimal_18_2 withholding_amount
        decimal_18_2 grand_total
        decimal_18_2 payable_total
        nvarchar_20 status
        datetime2 issued_at "null"
        datetime2 cancelled_at "null"
        nvarchar_500 cancel_reason "null"
        datetime2 created_at
        bigint created_by FK "null"
    }
    ledger_entries {
        bigint id PK
        bigint tenant_id FK
        bigint party_id FK
        nvarchar_20 entry_type
        bigint invoice_id FK "null"
        bigint reversal_of_id FK "null"
        date entry_date
        decimal_18_2 debit
        decimal_18_2 credit
        char_3 currency
        nvarchar_20 payment_method "null"
        nvarchar_100 document_reference "null"
        nvarchar_500 description "null"
        datetime2 created_at
        bigint created_by FK "null"
    }
    login_codes {
        bigint id PK
        bigint tenant_id FK
        bigint user_id FK
        char_64 code_hash
        datetime2 expires_at
        int attempts
        datetime2 consumed_at "null"
        datetime2 created_at
    }
    login_throttle {
        char_64 key_hash PK
        int failures
        datetime2 window_started_at
        datetime2 locked_until "null"
        datetime2 updated_at
    }
    note_daily_counters {
        bigint tenant_id PK,FK
        date issue_date PK
        int next_value
    }
    note_series {
        bigint id PK
        bigint tenant_id FK
        nvarchar_10 series_code
        int start_number
        int end_number
        int next_number
        tinyint number_width
        nvarchar_200 description "null"
        bit is_active
        datetime2 created_at
        bigint created_by FK "null"
    }
    parties {
        bigint id PK
        bigint tenant_id FK
        nvarchar_200 name
        nvarchar_100 tax_office "null"
        nvarchar_11 tax_number "null"
        nvarchar_500 address "null"
        nvarchar_30 phone "null"
        nvarchar_254 email "null"
        bit is_customer
        bit is_shipper
        bit is_receiver
        bit withholding_applies
        bit is_active
        datetime2 created_at
        bigint created_by FK "null"
        tinyint province_code FK "null"
        smallint district_id FK "null"
    }
    provinces {
        tinyint code PK
        nvarchar_30 name UK
    }
    roles {
        nvarchar_20 code PK
        nvarchar_50 name_tr UK
        nvarchar_200 description
        tinyint sort_order
    }
    tenants {
        bigint id PK
        nvarchar_20 code UK
        nvarchar_200 title
        nvarchar_100 tax_office
        nvarchar_11 tax_number
        nvarchar_500 address
        nvarchar_30 phone "null"
        decimal_5_4 default_vat_rate
        decimal_5_4 default_withholding_rate
        bit is_active
        datetime2 created_at
        varbinary logo_data "null"
        nvarchar_50 logo_content_type "null"
        datetime2 logo_updated_at "null"
        int max_users "null"
        int max_admins "null"
        bit ai_enabled
    }
    transport_jobs {
        bigint id PK
        bigint tenant_id FK
        nvarchar_20 job_number
        bigint customer_id FK "null"
        bigint shipper_id FK "null"
        bigint receiver_id FK "null"
        nvarchar_500 origin_address "null"
        nvarchar_500 destination_address "null"
        bigint vehicle_id FK "null"
        nvarchar_15 trailer_plate "null"
        bigint driver_id FK "null"
        nvarchar_500 cargo_description "null"
        decimal_18_3 actual_quantity "null"
        nvarchar_10 unit "null"
        nvarchar_20 price_type
        decimal_18_3 billable_quantity "null"
        decimal_18_2 unit_price "null"
        char_3 currency
        nvarchar_100 shipper_waybill_ref "null"
        date planned_date "null"
        datetime2 delivered_at "null"
        nvarchar_20 execution_status
        nvarchar_20 invoicing_status
        nvarchar_500 cancel_reason "null"
        nvarchar_1000 notes "null"
        datetime2 created_at
        bigint created_by FK "null"
        datetime2 updated_at "null"
        timestamp row_version
        nvarchar_50 product_code "null"
    }
    transport_note_events {
        bigint id PK
        bigint tenant_id FK
        bigint note_id FK
        nvarchar_20 event_type
        bigint user_id FK
        datetime2 occurred_at
        nvarchar_500 detail "null"
    }
    transport_notes {
        bigint id PK
        bigint tenant_id FK
        bigint job_id FK
        bigint series_id FK
        nvarchar_10 series_code FK
        int sequence_number
        nvarchar_30 document_number
        nvarchar_20 status
        date issue_date
        datetime2 issued_at
        bigint issued_by FK
        int print_count
        datetime2 last_printed_at "null"
        bigint last_printed_by FK "null"
        nvarchar_20 cancel_reason_code "null"
        nvarchar_500 cancel_reason_text "null"
        datetime2 cancelled_at "null"
        bigint cancelled_by FK "null"
        nvarchar_64 idempotency_key "null"
        nvarchar_20 template_version
        datetime2 created_at
        bigint created_by FK "null"
        int daily_sequence
        snapshot ss_columns "30 frozen ss_* columns"
    }
    users {
        bigint id PK
        bigint tenant_id FK
        nvarchar_254 email UK
        nvarchar_255 password_hash
        nvarchar_150 full_name
        nvarchar_20 role FK
        bit is_active
        datetime2 last_login_at "null"
        datetime2 created_at
        bigint created_by FK "null"
        int token_version
    }
    vehicles {
        bigint id PK
        bigint tenant_id FK
        nvarchar_15 plate_number
        nvarchar_20 vehicle_type
        nvarchar_20 ownership_type
        nvarchar_15 default_trailer_plate "null"
        bit is_active
        datetime2 created_at
        bigint created_by FK "null"
        nvarchar_200 owner_title "null"
    }
```

## Tüm yabancı anahtarlar

| Alt tablo | Kolon(lar) | Üst tablo | Zorunluluk |
|---|---|---|---|
| account_tokens | tenant_id, created_by | users | optional |
| account_tokens | tenant_id | tenants | required |
| account_tokens | tenant_id, user_id | users | required |
| audit_log | tenant_id, actor_user_id | users | optional |
| audit_log | tenant_id | tenants | required |
| districts | province_code | provinces | required |
| document_counters | tenant_id | tenants | required |
| drivers | tenant_id, created_by | users | optional |
| drivers | tenant_id | tenants | required |
| expenses | tenant_id, created_by | users | optional |
| expenses | tenant_id, job_id | transport_jobs | optional |
| expenses | tenant_id | tenants | required |
| expenses | tenant_id, vehicle_id | vehicles | required |
| invoice_items | tenant_id, created_by | users | optional |
| invoice_items | tenant_id, invoice_id | invoices | required |
| invoice_items | tenant_id, job_id | transport_jobs | required |
| invoice_items | tenant_id, transport_note_id | transport_notes | required |
| invoice_items | tenant_id, transport_note_id, job_id | transport_notes | required |
| invoice_items | tenant_id | tenants | required |
| invoices | tenant_id, created_by | users | optional |
| invoices | tenant_id, customer_id | parties | required |
| invoices | tenant_id | tenants | required |
| ledger_entries | tenant_id, created_by | users | optional |
| ledger_entries | tenant_id, invoice_id | invoices | optional |
| ledger_entries | tenant_id, invoice_id, party_id | invoices | optional |
| ledger_entries | tenant_id, party_id | parties | required |
| ledger_entries | tenant_id, reversal_of_id | ledger_entries | optional |
| ledger_entries | tenant_id | tenants | required |
| login_codes | tenant_id | tenants | required |
| login_codes | tenant_id, user_id | users | required |
| note_daily_counters | tenant_id | tenants | required |
| note_series | tenant_id, created_by | users | optional |
| note_series | tenant_id | tenants | required |
| parties | tenant_id, created_by | users | optional |
| parties | province_code, district_id | districts | optional |
| parties | province_code | provinces | optional |
| parties | tenant_id | tenants | required |
| transport_jobs | tenant_id, created_by | users | optional |
| transport_jobs | tenant_id, customer_id | parties | optional |
| transport_jobs | tenant_id, driver_id | drivers | optional |
| transport_jobs | tenant_id, receiver_id | parties | optional |
| transport_jobs | tenant_id, shipper_id | parties | optional |
| transport_jobs | tenant_id | tenants | required |
| transport_jobs | tenant_id, vehicle_id | vehicles | optional |
| transport_note_events | tenant_id, note_id | transport_notes | required |
| transport_note_events | tenant_id, user_id | users | required |
| transport_note_events | tenant_id | tenants | required |
| transport_notes | tenant_id, cancelled_by | users | optional |
| transport_notes | tenant_id, created_by | users | optional |
| transport_notes | tenant_id, issued_by | users | required |
| transport_notes | tenant_id, job_id | transport_jobs | required |
| transport_notes | tenant_id, last_printed_by | users | optional |
| transport_notes | tenant_id, series_id | note_series | required |
| transport_notes | tenant_id, series_id, series_code | note_series | required |
| transport_notes | tenant_id | tenants | required |
| users | tenant_id, created_by | users | optional |
| users | role | roles | required |
| users | tenant_id | tenants | required |
| vehicles | tenant_id, created_by | users | optional |
| vehicles | tenant_id | tenants | required |
