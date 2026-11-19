# language: tr
# Kaynak: kabul tablosu AT-10..17.
Özellik: Faturalama ve cari hesap

  Senaryo: AT-10 Basılan miktar ile faturalanan miktar ayrıdır
    Diyelim ki sefer 18 ton taşıdı ve sözleşme gereği 25 ton faturalanır
    O zaman irsaliyede 18, fatura kaleminde 25 x birim fiyat yazar

  Senaryo: AT-11 Sefer başı fiyat
    Diyelim ki fiyat türü "sefer başı" ve bedel 15.000 TL
    O zaman fatura kalemi "1 sefer x 15.000" olur

  Senaryo: AT-12 Aynı irsaliye iki faturada olamaz
    Diyelim ki bir irsaliye taslak faturada duruyor
    Eğer aynı irsaliye başka bir faturaya eklenmek istenirse
    O zaman "NOTE_ALREADY_INVOICED" hatası döner

  Senaryo: AT-13 Fatura iptali ters kayıt üretir ve yeniden faturalamaya izin verir
    Diyelim ki düzenlenmiş bir fatura var
    Eğer fatura iptal edilirse
    O zaman cariye ters (alacak) kayıt düşer ve seferler "faturalanmamış" olur
    Ve aynı irsaliye yeni faturaya eklenebilir
    Ve eski kalemler silinmez, pasif olarak durur

  Senaryo: AT-14 KDV ve tevkifat
    Diyelim ki ara toplam 100.000 TL, KDV %20, tevkifat 2/10
    O zaman KDV 20.000, tevkifat 4.000, ödenecek 116.000 olur
    Ve cariye 116.000 borç yazılır

  Senaryo: AT-15 Kısmi tahsilat
    Diyelim ki müşterinin borcu 116.000 TL
    Eğer 50.000 TL tahsil edilirse
    O zaman bakiye 66.000 TL olur ve ekstrede yürüyen bakiye doğru görünür

  Senaryo: AT-16 Araç gideri müşteri bakiyesini etkilemez
    Eğer araca gider girilirse
    O zaman müşteri bakiyesi ve fatura toplamları değişmez

  Senaryo: AT-17 Faturadaki irsaliye iptal edilemez
    Diyelim ki irsaliye aktif bir faturada
    Eğer irsaliye iptal edilmek istenirse
    O zaman işlem reddedilir
