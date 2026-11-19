# language: tr
# Kaynak: kabul tablosu AT-18..25.
Özellik: Yapay zekâ yardımcısı, roller ve güvenlik

  Senaryo: AT-18 Anahtar yoksa yardımcı yine çalışır
    Diyelim ki yapay zekâ anahtarı boş
    Eğer serbest metin ayrıştırılırsa
    O zaman yanıt 200 olur, kaynak "FALLBACK" görünür, plaka ve tonaj yakalanır

  Senaryo: AT-19 Kişisel veri dışarı gitmez
    Eğer metinde TC kimlik numarası varsa
    O zaman yapay zekâ servisine giden istekte maskelenmiştir

  Senaryo: AT-20 Muhasebeci irsaliye kesemez
    Eğer FINANCE rolündeki kullanıcı irsaliye düzenlerse
    O zaman 403 döner

  Senaryo: AT-21 İrsaliye hazırlayıcı sınırı
    Eğer DISPATCHER sefer girer ve irsaliye yazdırırsa
    O zaman başarılı olur
    Ama fatura, kullanıcı ve denetim uçlarında 403 alır

  Senaryo: AT-22 İzleyici hiçbir şey yazamaz
    Eğer VIEWER bir yazma işlemi denerse
    O zaman 403 döner

  Senaryo: AT-23 Denetim izi silinemez
    Eğer davet, rol değişikliği, pasifleştirme veya giriş denemesi olursa
    O zaman "audit_log" içinde aktörüyle görünür
    Ve satır değiştirilemez ya da silinemez

  Senaryo: AT-24 Rol değişince açık oturum kapanır
    Eğer bir kullanıcının rolü değişirse
    O zaman açık oturumu 401 olur
    Ve kimse kendi rolünü değiştiremez

  Senaryo: AT-25 Parola deneme sınırı
    Eğer 5 yanlış parola girilirse
    O zaman doğru parola bile 429 alır
    Ve bilinmeyen e-posta aynı yanıtı verir
    Ve 15 dakika sonra ya da parola sıfırlamayla giriş açılır
