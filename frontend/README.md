# Konvoy ön yüzü

Node.js 22 ile `frontend/` dizininde çalıştırın.

```sh
npm ci
npm run dev
```

Geliştirme sunucusu `http://localhost:5173` adresinde açılır. `/api` istekleri varsayılan olarak `http://127.0.0.1:8000` adresindeki Konvoy API'sine iletilir. Farklı bir API adresi için `KONVOY_API_TARGET` ayarlanabilir.

`npm run build` çıktısını yayınlayan sunucu, ön yüz rotaları için `index.html` dosyasına dönmeli ve `/api` isteklerini aynı alan adında Konvoy API'sine yönlendirmelidir.

```sh
npm run lint
npm run build
npm run generate:api
```

Son komut, API sözleşmesi değiştiğinde `docs/api/openapi.json` üzerinden TypeScript tiplerini yeniden üretir.
