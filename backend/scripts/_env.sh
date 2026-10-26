# Ortak ortam ayarı. Diğer betikler `source scripts/_env.sh` ile yükler; tek başına çalıştırılmaz.
#
# macOS + Homebrew: Microsoft ODBC sürücüsü OpenSSL 4'ü yükleyemiyor, ama Homebrew'un
# varsayılan "openssl" kısayolu artık OpenSSL 4'e gidiyor. Sürücüye OpenSSL 3'ü gösteriyoruz.
# Linux/sunucuda bu blok çalışmaz (uname Darwin değildir), yani prod'u etkilemez.
#
# Not: `uv run` macOS'ta DYLD_* değişkenlerini siler ve sürücü OpenSSL'i bulamaz. Bu yüzden
# betikler `uv run` yerine sanal ortamdaki programları (.venv/bin/...) doğrudan çağırır.

if [[ "$(uname)" == "Darwin" && -d /opt/homebrew/opt/openssl@3/lib ]]; then
  export DYLD_LIBRARY_PATH="/opt/homebrew/opt/openssl@3/lib${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
fi
