-- =====================================================================================
-- 025_party_province_district.sql : FİRMA ADRESİNDE İL / İLÇE LİSTEDEN SEÇİLİR
-- =====================================================================================
-- Önceden `parties.city` serbest yazıydı ("İstanbul", "istanbul", "İST"...) ve şehir adres
-- metninde de tekrar ediyordu (aynı bilgi iki yerde: normalizasyon kusuru). Artık:
--   * province_code -> provinces.code (plaka kodu)
--   * district_id   -> districts.id; (province_code, district_id) çifti TEK FK ile bağlanır,
--     böylece ilçe başka bir ile ait OLAMAZ (Kadıköy, Ankara'ya yazılamaz).
--   * address yalnızca mahalle / cadde / sokak / no taşır; il ve ilçe adı tablolardan gelir.
--   * İrsaliye, düzenleme anında "adres, ilçe / il" metnini ss_*_address'e fotoğraflar
--     (servis); belge tabloları ve değişmezlik trigger'ı DEĞİŞMEZ.
--
-- Eski kayıtlar: dolu `city` değeri il adıyla büyük/küçük harf ve Türkçe karakter gözetmeden
-- eşlenir (Latin1_General_100_CI_AI: "istanbul", "ISTANBUL", "Istanbul" = "İstanbul";
-- "Sanliurfa" = "Şanlıurfa"). Bu karşılaştırmada iki il adı birbirine eşit DEĞİLDİR (81'i de
-- ayrıdır), yani eşleşme tektir. Türkçe collation "Istanbul"u eşlemezdi. EŞLEŞMEYEN tek kayıt
-- bile varsa migration DURUR ve hiçbir şey değişmez (bilgi sessizce kaybolmasın); önce o
-- kayıtlar düzeltilir. İlçe eski kayıtlarda boş kalır, kart düzenlenince seçilir.

ALTER TABLE dbo.parties ADD
    province_code TINYINT  NULL,
    district_id   SMALLINT NULL;
GO

ALTER TABLE dbo.parties ADD
    CONSTRAINT FK_parties_province FOREIGN KEY (province_code) REFERENCES dbo.provinces (code),
    CONSTRAINT FK_parties_district FOREIGN KEY (province_code, district_id)
        REFERENCES dbo.districts (province_code, id),
    CONSTRAINT CK_parties_district_needs_province
        CHECK (district_id IS NULL OR province_code IS NOT NULL);
GO

UPDATE p
   SET province_code = pr.code
  FROM dbo.parties AS p
  JOIN dbo.provinces AS pr
    ON pr.name COLLATE Latin1_General_100_CI_AI
     = LTRIM(RTRIM(p.city)) COLLATE Latin1_General_100_CI_AI;
GO

DECLARE @unmatched INT = (
    SELECT COUNT(*) FROM dbo.parties
     WHERE province_code IS NULL AND NULLIF(LTRIM(RTRIM(city)), N'') IS NOT NULL
);
IF @unmatched > 0
BEGIN
    DECLARE @message NVARCHAR(400) = CONCAT(
        N'025: ', @unmatched, N' firmanın şehri bir il adıyla eşleşmedi. ',
        N'Önce bu kayıtları düzeltin: SELECT id, tenant_id, name, city FROM dbo.parties ',
        N'WHERE province_code IS NULL AND NULLIF(LTRIM(RTRIM(city)), N'''') IS NOT NULL');
    THROW 50050, @message, 1;
END
GO

ALTER TABLE dbo.parties DROP COLUMN city;
GO
