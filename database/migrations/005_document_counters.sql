-- =====================================================================================
-- 005_document_counters.sql : İÇ NUMARA SAYAÇLARI (OQ-12)
-- =====================================================================================
-- Sefer numarası (S-2026-000123) ve fatura numarası (F-2026-0001) iç referanstır. İrsaliye
-- numarasından farklı olarak bunlarda BOŞLUK olabilir (hata alan işlemde numara harcanırsa
-- sorun değil), ama iki isteğin AYNI numarayı almaması şarttır.
--
-- Neden MAX()+1 değil? İki istek aynı anda en büyük numarayı okur, ikisi de aynı değeri üretir
-- (yarış koşulu). Bunun yerine her (şirket, tür, yıl) için bir SAYAÇ satırı tutulur ve
-- kilitlenerek artırılır.
--
-- Bu dosya rapordaki "açık soru" OQ-12'nin önerilen varsayılan çözümüdür. Numaranın görünümü
-- (S-yıl-6 hane, F-yıl-4 hane) uygulama katmanında biçimlendirilir; veritabanı yalnızca
-- sıra değerini verir.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Sayaç tablosu: her (tenant, tür, yıl) için sıradaki değer. Yeni yıl = yeni satır = numara 1'den başlar.
CREATE TABLE dbo.document_counters (
    tenant_id     BIGINT        NOT NULL,
    counter_type  NVARCHAR(20)  NOT NULL,   -- JOB = sefer numarası, INVOICE = fatura numarası
    [year]        SMALLINT      NOT NULL,   -- numaranın ait olduğu yıl
    next_value    INT           NOT NULL CONSTRAINT DF_document_counters_next DEFAULT 1,  -- SIRADAKİ verilecek değer
    CONSTRAINT PK_document_counters PRIMARY KEY (tenant_id, counter_type, [year]),
    CONSTRAINT FK_document_counters_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id),
    CONSTRAINT CK_document_counters_type CHECK (counter_type IN ('JOB', 'INVOICE')),
    CONSTRAINT CK_document_counters_year CHECK ([year] BETWEEN 2000 AND 2999),
    CONSTRAINT CK_document_counters_next CHECK (next_value >= 1)
);
GO

-- Sıradaki numarayı verir ve sayacı ilerletir. Satır yoksa (o yılın ilk numarası) oluşturur.
--
-- UPDLOCK + HOLDLOCK: "olmayan satırı da kilitle" demektir (anahtar aralığı kilidi). İki istek
-- aynı anda ilk numarayı almaya çalışırsa ikisi birden INSERT yapamaz; biri bekler ve ikincisi
-- sayaç satırını hazır bulur. Bu kilit olmasa ikinci INSERT birincil anahtar hatası verirdi.
--
-- 003'teki prosedür gibi, bu da çağıranın transaction'ı içinde çalışır (kilit ve geri alma
-- davranışı buna bağlıdır), dışarıda transaction yoksa hata verir.
CREATE OR ALTER PROCEDURE dbo.sp_next_document_number
    @tenant_id     BIGINT,
    @counter_type  NVARCHAR(20),   -- 'JOB' veya 'INVOICE'
    @year          SMALLINT,
    @value         INT OUTPUT      -- verilen numara buraya yazılır
AS
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_next_document_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    -- Sayaç satırı varsa: bir artır ve eski değeri (şimdi verilecek numarayı) al.
    UPDATE dbo.document_counters WITH (UPDLOCK, HOLDLOCK)
       SET next_value = next_value + 1
    OUTPUT deleted.next_value INTO @out(n)
     WHERE tenant_id = @tenant_id AND counter_type = @counter_type AND [year] = @year;

    IF NOT EXISTS (SELECT 1 FROM @out)
    BEGIN
        -- Satır yok: bu yılın ilk numarası. 1 verilir, sıradaki değer 2 olarak kaydedilir.
        INSERT INTO dbo.document_counters (tenant_id, counter_type, [year], next_value)
        VALUES (@tenant_id, @counter_type, @year, 2);
        SET @value = 1;
    END
    ELSE
        SELECT @value = n FROM @out;
END
GO
