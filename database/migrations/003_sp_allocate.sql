-- =====================================================================================
-- 003_sp_allocate.sql : BOŞLUKSUZ İRSALİYE NUMARASI (ADR-04)
-- =====================================================================================
-- Sorun: İrsaliye numaraları matbu koçanda önceden basılıdır ve ATLAMADAN ilerlemelidir
-- (1, 2, 3 ...). Aynı anda iki operatör "düzenle" tuşuna basarsa ikisi de aynı numarayı
-- almamalı, ve işlem yarıda hata verirse numara boşa harcanmamalıdır.
--
-- Çözüm: Numarayı, irsaliye kaydını yazan transaction'ın İÇİNDE tek bir UPDATE ile alırız.
--   * UPDATE ... OUTPUT tek ifadedir ve kilitliyken çalışır (atomik): iki istek aynı numarayı alamaz.
--   * Transaction geri alınırsa sayaç da geri alınır, yani numarada BOŞLUK oluşmaz.
-- Bu yüzden SEQUENCE, IDENTITY ve MAX()+1 yöntemleri KULLANILMAZ: üçü de rollback'te numarayı
-- geri vermez ya da yarış koşulu üretir.
--
-- Önemli: Prosedür KENDİ transaction'ını açmaz. Transaction'ı çağıran kod açar; çünkü numaranın
-- irsaliye kaydıyla AYNI transaction'da olması gerekir. Dışarıda transaction yoksa hata verir.
--
-- Kullanım örneği (uygulama kodunda):
--   BEGIN TRAN;
--     EXEC dbo.sp_allocate_note_number @tenant_id, @series_id, @n OUTPUT;
--     INSERT INTO transport_notes (...sequence_number = @n...);
--   COMMIT;

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE OR ALTER PROCEDURE dbo.sp_allocate_note_number
    @tenant_id BIGINT,     -- hangi şirketin koçanı (başka şirketin serisi kullanılamaz)
    @series_id BIGINT,     -- hangi koçan aralığı
    @allocated INT OUTPUT  -- verilen numara buraya yazılır
AS
BEGIN
    SET NOCOUNT ON;
    -- Dışarıda transaction yoksa numara kalıcı harcanır ve rollback ile geri alınamaz; reddet.
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_allocate_note_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    -- Sayacı bir artırır ve ESKİ değeri (yani şimdi verilen numarayı) @out'a yazar.
    -- UPDLOCK + ROWLOCK: satırı güncelleme amaçlı kilitler, başkası araya giremez.
    -- Koşullar: doğru tenant, aktif seri ve koçan bitmemiş (next_number <= end_number).
    UPDATE dbo.note_series WITH (UPDLOCK, ROWLOCK)
       SET next_number = next_number + 1
    OUTPUT deleted.next_number INTO @out(n)
     WHERE id = @series_id
       AND tenant_id = @tenant_id
       AND is_active = 1
       AND next_number <= end_number;

    -- Hiç satır güncellenmediyse: seri yok, pasif, başka tenant'ın veya koçan bitti.
    IF NOT EXISTS (SELECT 1 FROM @out)
        THROW 50002, 'SERIES_EXHAUSTED_OR_INACTIVE', 1;

    SELECT @allocated = n FROM @out;
END
GO
