# language: tr
# Kaynak: docs/PROJECT_SOURCE.md kabul tablosu (AT-01..09). Otomatik karşılıkları backend/tests/ altındadır.
Özellik: İrsaliye numaralama ve şirket izolasyonu

  Senaryo: AT-01 Şirketler birbirinin verisini göremez
    Diyelim ki A ve B şirketlerinin her birinde "A" serisi var
    Ve iki şirket de kendi "A" serisinde "000001" numaralı irsaliyeyi bastı
    Eğer A şirketinin kullanıcısı B şirketinin sefer, irsaliye veya fatura numarasını çağırırsa
    O zaman yanıt "bulunamadı" (404) olur

  Senaryo: AT-02 Başka şirketin aracı seferde kullanılamaz
    Eğer A şirketinin seferine B şirketinin araç numarası yazılırsa
    O zaman kayıt reddedilir ve veritabanına yazılmaz

  Senaryo: AT-03 Yirmi paralel irsaliye ardışık numara alır
    Diyelim ki 20 taslak sefer var
    Eğer 20 irsaliye aynı anda kesilirse
    O zaman 20 benzersiz ve ardışık numara oluşur, aralarında boşluk kalmaz

  Senaryo: AT-04 Çift tıklama ikinci irsaliye üretmez
    Eğer aynı sefer için aynı "Idempotency-Key" ile iki istek aynı anda gelirse
    O zaman tek irsaliye oluşur
    Ve farklı anahtarla gelen ikinci istek "NOTE_ALREADY_ISSUED" hatası alır

  Senaryo: AT-05 Hata olursa numara yanmaz
    Eğer irsaliye düzenlenirken bir hata çıkarsa
    O zaman koçanın "sıradaki numara" değeri değişmez

  Senaryo: AT-06 Basılmış belge sonradan değişmez
    Diyelim ki bir irsaliye düzenlendi
    Eğer araç plakası ve firma unvanı sonradan değiştirilirse
    O zaman baskı verisi eski değerleri gösterir
    Ve veritabanında irsaliye alanını doğrudan değiştirmeye çalışmak reddedilir

  Senaryo: AT-07 Yeniden baskı numarayı değiştirmez
    Eğer aynı irsaliye iki kez basılırsa
    O zaman numara aynı kalır, baskı sayısı 2 olur, koçan ilerlemez

  Senaryo: AT-08 Bozulan form yeni numara alır
    Eğer irsaliye "SPOILED_FORM" nedeniyle iptal edilirse
    O zaman sefer taslağa döner
    Ve yeniden düzenlenen irsaliye sonraki numarayı alır
    Ve iptal edilen numara listede "İptal" olarak görünür

  Senaryo: AT-09 Koçan bitince uyarı verilir
    Diyelim ki koçanın son numarası kullanıldı
    Eğer yeni irsaliye düzenlenmek istenirse
    O zaman "SERIES_EXHAUSTED" hatası döner

  Senaryo: AT-29 İrsaliyenin günlük sırası
    Diyelim ki aynı gün şirket üç irsaliye düzenledi
    O zaman formdaki "Sıra" 1, 2 ve 3 olur
    Ve ertesi gün yeniden 1'den başlar
    Ve bozulup iptal edilen irsaliye de sayılır, yeniden kesilen sonraki sırayı alır
    Ve 20 irsaliye aynı anda kesilse bile sıralar çiftsiz ve boşluksuz kalır
    Ve hata olursa sıra geri alınır
    Ve bir kez yazılan sıra sonradan değiştirilemez

