# Durum — iş akışı: `docs/WORKFLOW.md`
## Şu an
- Mod: Normal; Claude-only döneminden bekleyen GPT incelemesi kapandı.
- Lead/reviewer/implementer tanımı GPT‑6.2 Sol (implementer pasif); Luna/Claude değişmedi. ARCH-A tamam: smoke/kapanış STATE'te; ARCH bayat durumları güncellenir, karar çatışmasında durulur.
- Uzlaştırma yedek dalı korunur; push yalnız açık kullanıcı talebi ve hedefle.
## Sıradaki iş
- v0.1 kapandı (`v0.1.0`): son gate 8/8, kullanıcı Docker Compose kabulü 5/5 PASS; plansız v0.1 zorunluluğu saptanmadı.
- 1. **Ö1 (onaylı, başlanmadı):** `docs/WORKFLOW.md`'ye her iş kapanışında, sıfır olsa da, net `Satır farkı: uygulama +X / test +Y` raporunu ekle. Eşik, otomasyon ve commit engeli yok.
- 2. **OPS-RESTORE (sıradaki bakım, başlanmadı):** Canlı kuruluma yazmadan ayrı bir Compose ortamında yedekten geri dön; geçmiş ve katalogdaki dosya bağlantılarını doğrula.
- 3. **OPS-CI (prova sonrası, kapsam onayı bekliyor):** Tek GitHub Actions workflow ile push ve PR'da mevcut komutları çalıştır: Dockerfile ile aynı Python 3.12'de backend pytest/Ruff/mypy, frontend test/lint. Yeni validator, image registry, deploy, homelab erişimi ve secret kapsam dışı.
- Paralel: normal kullanımda takılınan yerler v0.2 kapsamı için not edilir. Onay bekleyen diğer adaylar: non-root container, yt-dlp sabitleme ve v0.2 kapsamı.
- **DOCS-ARCH-SPLIT (onaysız öneri):** `ARCHITECTURE.md` güncel mimari referansı olarak kalsın; kararlar `docs/decisions/`, milestone tasarım ve tarihçesi `docs/design/` altında, durum `STATE.md`'de. İçerik silinmez; taşınır ve linklenir, onaylı kararlarla öneriler ayrı kalır. İlk adım yalnız kapanmış milestone tarihçesi; kalanı sonraya.
- **Library → Dosyayı indir (v0.2, onaysız öneri; M8'den ayrı):** App Library veya Plex'te kayıtlı tek parçayı tarayıcıdan olduğu gibi indir; yeniden dönüştürme, sunucuda ek kopya ve albüm ZIP'i ilk kapsamın dışında.
- Bekleyen toplu Compose smoke (UI-VERSION): başlıkta uygulama sürümü `Backend online` yanında görünür; dar ekranda yerleşim ve okunabilirlik korunur.
## Açık kararlar
- M6.6 güvenilir albüm grubu/ön hazırlık ve çoklu album_artists klasör değeri; M6.7 cover.jpg seçimi açık.
- M6.9 yalnız seçim ekranından kullanıcı isterse; MB/CAA aday, hak/API/embed koşulları o işte netleşecek.
- Mutagen lisansı kişisel kullanıma engel değil; dağıtım uyumu notu sürer. M9 kalite/boyut bekler.
- S2 v0.1 sonrası. Q3b-2/3c `Already exists` de v0.1 sonrası; güvenli numara ve çözünürlük eki kalır. Aday ve açık review bulguları `wip/already-exists` dalında; katalog eşleşmesi (SPEC §16) gerekirse önce koleksiyonlarda.
- M6.5 platform ikonları: YouTube Music/Shorts görsel PASS, Other yalnız otomatik test.
## Açık bulgular
- M7-PlexLayout should-fix: diğer iki FFmpeg timeout testinin marker yarışı ve Retry test adı.
- M6.7 should-fix: ARCH §14 eski yalnız-etiket tekrar denemesi.
- v0.1 UI should-fix: UI-HISTORY-ROW için SPEC §17 tarih/rozet; UI-ACTIVITY-TAG-PROGRESS için canlı SSE teslimi ve replay'i birlikte doğrulayan test.
- Bulgu 3a should-fix: göreli girdi testi.
- M7-LibraryCopyAPI/Collection should-fix: kalıcı koleksiyon Retry entegrasyon testi, SPEC §11/ARCH §19 durum metni ve eski katalog testinde zaman aşımı bağımlılığı.
- M7-LibraryCopyUI should-fix: Plex geçici kaybolursa opt-in temizliği; işaret kaldırma/bekleyen POST testi.
- M7-PlexLayout should-fix: S3 gate sayıları tutarsız.
- M6.5 metin etiketi should-fix: ARCH §14 probe başlığı notu.
- M6.5-T2 should-fix: seek hata ayrıntısı ve ses-önce çoklanmış Ogg testi.
- M6-LastSelection should-fix: aynı sayfada tekrarlanan analiz kimliğiyle tekil MP3 geçiş testi.
- M7-PlexDownload should-fix: yayında yazma reddini root altında deterministik EACCES ile test et.
- [v0.1 denetimi](docs/security/v0.1-audit.md): SEC-01 FFmpeg girdi sınırı, SEC-02 sessiz staging temizliği, SEC-03 analiz iptali ve SEC-04 tek işin DB hatası sonrası aktif kalması açık takipler.
- Boşta restart HTTP kapanış zaman aşımı Fedora Compose'da gözlendi, homelab SEC-04a denemesinde tekrarlanmadı; kök neden doğrulanmadı.
- should-fix: eski conversion durumları (SPEC §8–9, ARCH M6); yeni silme onayında önceki Library refresh uyarısı kalabilir.
- should-fix: collection başarılı convert/caller-cancel testi sleep(0) ile deterministik değil; single başarılı convert+iptal ek testi eksik. Üretim hatası bulunmadı.
- Q3 should-fix: hata zincirinde yol gizleme ve fstat hatasında fd kapanış testi. M9-L tıklanabilirlik ve popup/satır içi genişleme açık.
- New Download adı v0.1'de kalır; K2 v0.2. M6.5-UI-History should-fix: yeniden bağlantıda taşınan panel içindeki klavye odağı kaybolabilir.
- UI-NEW-DOWNLOAD should-fix: Enter/geçersiz URL ve Retry null hint testleri; UI_DIRECTION platform referansları, SPEC §5 View Activity ve §6 akış şeması.
- UI-MEDIA-KIND should-fix: tekil YouTube Music URL + null hint isteği ve iki ses akışında variant seçimi/sıfırlama testleri.
- M6.5-UI-History-Multi test takibi: yalnız canlı Activity olayı ve Retry'a uygun toplu fixture.
- network_error/Deno bağı kanıtsız. Analiz +25/hepsi v0.2. Should-fix M6.5-UI-Errors: Queue detayında çocuk hata metni için doğrudan test.
- Fedora Python 3.14: child storage pidfd hedefli test geçti. SEC-04a should-fix: gerçek async SQLite kilit testi, genişletilmiş/LOCKED kod testi, sıfır/negatif yoklama ayarında pozitif hata beklemesi.
- should-fix: child Skip Existing Activity uyarısı yok; ayrı lifecycle/transaction işi. Queue satırsız kayıp Retry yanıtı + polling testi açık.
- should-fix: modelsiz implement resume CLI hatasının belgelenmesi ve izleyici partial-line testinin deterministikliği açık; restart/model reload ve farklı-rol resume izolasyonu kanıtsız.
- should-fix: lead.md eski bootstrap referansı.
- Takip: scripts/claude-agent.py review prompt'unu yeni review sınıf sınırıyla eşitle; ARCH §59 zamanlaması erteleme kararı öncesinden.
- should-fix: geniş git diff/log izinleri --output seçeneğini dışlamıyor; yalnız salt-okunur biçimler kullanılır, config bakımı ayrı.
- gh PR wildcard'ları repo/hedef/body-file sınırını sağlamaz; açık repo/base/head ve düz metin body kullanılmalı.
- Canlı slash yüklenmesi ve tüm ask/deny/yol dışı izin sınırları doğrulanmış değil.
- Teknik takip: non-root UID/GID→M7/S1 ayrı Opus işi; yt-dlp sabitleme, Python3.12 CI.
## Son gate
- 2026-12-03 v0.1 son gate 8/8 PASS, yerel Linux: backend pytest 4006 geçti/3 atlandı/5 uyarı; frontend 492 test, kontrast 20/20. Compose kabulü ayrı.
## Bilinen riskler
- M6-Q20: tavan dışı yedek seçim otomatik testte geçti; canlı doğrulama için uygun kaynak bulunmadı.
- Q3 Compose kullanıcı denemesinde düğme geometrisi ve oynatma denenmedi; PlexDownload homelab denemesi Plex taramasını kapsamıyordu.
- Accepted (M7-PlexDownload): doğrulanamayan kopya diskte kalabilir; yayın ile katalog commit'i arasında kesinti olursa Retry dosyaları ezmeden fazladan fiziksel kopya bırakabilir.
- Accepted (M6.5-T2): düşen/yinelenen TXXX değişmeden reddedilebilir (ID3v2.4 dahil).
- Q3 depolama sınırı testi macOS Compose/Linux VM ile sınırlı; homelab'da aynı sınır testi yapılmadı, fail-closed koruma desteklenen kurulumda yanlış ret verebilir.
- Sonraki FFmpeg smoke raporunda atlanan test varsa bildir; host sonucu container binary doğrulaması değildir.
- Accepted: YouTube'da aynı gerçek başlık ve eksik availability yanlışlıkla elenebilir. Queue Retry hatası yüzey kaybolunca tekrar seslendirilebilir.
- Accepted: smoke idle kontrolü atomik değil; testte başka iş başlatılmaz; kullanıcı ağ/restart kurtarma PASS.
- Accepted: Original remux EXIT_STATUS içindeki disk/izin hatası genel uyarıda kalabilir (PRODUCT_SPEC §14).
- Accepted: commit anında iptal canlı child uyarısını kaçırabilir; kayıt DB'de kalır, Activity sorgusu veya cursorla replay'den erişilir.
- Accepted: private staging lstat/FFmpeg açılışı, stat/unlink ve inode'a yerinde yazma mutlak race koruması değil; eski token'lı çıktılar cleanup'a kadar disk kullanır.
- Accepted: kill sonrası 5 sn reap + en fazla 1 sn waiter drain; D-state garantisi yok,
  ek iptaller özgün kesintiyi değiştirmez; process-group kapsam dışı.
- Accepted: eski snapshot AAC/profil bilgisi düzeltilmedi; MPEG 69/6b/40.34 layer belirsiz;
  eksik/bozuk/diğer H.264 ve interlaced copy her cihazda uyumlu olmayabilir.
  Kaynak etiketi doğrulanmaz; timeout 3600 sn. Bozuk profil DTO/SSE'yi bozabilir; sessiz Original fallback yok.
- Gerçek ağ/container kurtarma denendi; collection remux ve dönüşüm iptali kullanıcı smoke'unda denenmedi.
- M6.2 containment planlama anında; nested yazmadan önce writer kök/parent doğrulamalı;
  root içi symlink davranışı TOCTOU koruması değil. Container root, yt-dlp pinsiz; hard link gerekli.
- Claude izinleri OS sandbox değil; built-in plugin'ler kalır, log kaynak metni içerebilir;
  izleyiciyi kapatmak işi durdurmaz, ana çağrı açık kalmalı.
- Accepted: Delete File stat/unlink penceresi, bazı terminal parent retryable alanları,
  ertelenmiş cancel 404/event temizliği; Elisa M4A sorunu oynatıcıya özgü.
- Accepted: HTTP5s iptali, Compose30s ve migration stop kurtarma sınırı. Q3 §59: sistemik SQLite COMMIT hatasında taze okuma yok, 500 dönülür ve sonraki işler korunur; kayıt kaldıysa Retry baştan başlayabilir. DB düzelince yeni Clear önizlemesi; kod işi yeniden açılmaz.
- Accepted (M7-StartupProbe): probe stat→unlink penceresinde yabancı dosya silinebilir; attacker already has write access; random probe name, deleted immediately.
- Starlette httpx→httpx2 deprecation uyarısı: şimdi iş değil, bağımlılık bakımında ele alınacak.
