# hrtodo

인사노무팀 업무 관리 (단일 `index.html` + Supabase)

## 주간 백업 (암호화)

`.github/workflows/backup.yml`이 매주 월요일 08:00(KST)에 Supabase의 전체 테이블을 내려받아
**AES-256으로 암호화한 파일**(`backups/hr_backup_YYYY-MM-DD.tar.gz.enc`)만 저장소에 올립니다.
이 저장소는 공개 저장소이므로 암호화되지 않은 데이터는 절대 올리지 않습니다.

- 필요한 시크릿 (Settings → Secrets and variables → Actions)
  - `SUPABASE_URL`, `SUPABASE_KEY` : 데이터 조회용
  - `BACKUP_PASSPHRASE` : 암호화 비밀번호 — **없으면 백업을 건너뜀**(평문으로 올리지 않음)
- 비밀번호는 별도의 안전한 곳에도 보관하세요. 잃어버리면 백업을 복원할 수 없습니다.
- 최근 12개만 유지합니다. Actions 탭에서 `Run workflow`로 즉시 실행할 수도 있습니다.

### 복원 방법

Git Bash(Windows) 또는 터미널(macOS/Linux)에서:

```bash
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
  -in backups/hr_backup_YYYY-MM-DD.tar.gz.enc -out backup.tar.gz
# 비밀번호를 물어보면 BACKUP_PASSPHRASE 값을 입력
tar -xzf backup.tar.gz   # backup/ 폴더에 테이블별 JSON 파일이 생김
```
