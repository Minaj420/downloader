#!/usr/bin/env bash
# OpenCode lead için dar Git arayüzü. Yalnız aşağıdaki işlemleri ve argümanları kabul eder;
# başka her şey reddedilir. Merge, dal silme, force push ve geçmiş yeniden yazma yoktur.
#
#   bash scripts/lead-git.sh branch <yeni-dal> <taban>          yerel dal oluştur (geçme)
#   bash scripts/lead-git.sh branch --switch <yeni-dal> <taban> yerel dal oluştur ve geç
#   bash scripts/lead-git.sh branch --wip <wip/ad>              HEAD'den wip/* aç ve geç;
#                                                               commit edilmemiş değişiklikler korunur
#   bash scripts/lead-git.sh push                               mevcut dal -> origin/<aynı ad>
#   bash scripts/lead-git.sh pr <hedef-dal> <başlık> <gövde>    pushlanmış mevcut daldan PR aç
#
# Kurallar docs/WORKFLOW.md “Lead Git yazma arayüzü (KARAR)” bölümündedir.
set -euo pipefail

die() { echo "lead-git: HATA: $*" >&2; exit 1; }
usage() {
  echo "Kullanım: bash scripts/lead-git.sh branch [--switch] <yeni-dal> <taban> |" \
       "branch --wip <wip/ad> | push | pr <hedef-dal> <başlık> <gövde>" >&2
  exit 2
}

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
export GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1

# Ad yalnız ASCII harf/rakam . _ - / ; ilk karakter tire değil; git ref kurallarına da uymalı.
valid_name() {
  [[ $1 =~ ^[A-Za-z0-9._/][A-Za-z0-9._/-]*$ ]] || return 1
  git check-ref-format --branch "$1" >/dev/null 2>&1
}

current_branch() {
  local b
  b="$(git symbolic-ref --quiet --short HEAD)" || die "detached HEAD; dal belirsiz"
  valid_name "$b" || die "mevcut dal adı izinli biçimde değil: $b"
  printf '%s' "$b"
}

require_clean() {
  local out
  out="$(git status --porcelain --untracked-files=normal)" || die "git status başarısız"
  [[ -z $out ]] || die "çalışma ağacı temiz değil"
}

require_origin() {
  git config --get remote.origin.url >/dev/null || die "origin remote'u yok"
}

# Etkin gönderim hedefi (pushurl/pushInsteadOf dahil) tek olmalı ve origin'in okuma
# adresiyle aynı olmalı; aksi halde push başka bir depoya gidebilir.
require_single_push_target() {
  local fetch push
  fetch="$(git remote get-url --all origin)" || die "origin adresi okunamadı"
  push="$(git remote get-url --push --all origin)" || die "origin gönderim adresi okunamadı"
  [[ -n $fetch && $fetch != *$'\n'* ]] || die "origin okuma adresi tek değil"
  [[ $push == "$fetch" ]] \
    || die "origin gönderim hedefi tek ve okuma adresiyle aynı değil; hedef belirsiz"
}

remote_sha() {  # origin üzerindeki refs/heads/<dal> SHA'sı; yoksa boş
  local out
  out="$(git ls-remote --heads origin "refs/heads/$1")" || die "origin okunamadı"
  printf '%s' "${out%%[[:space:]]*}"
}

github_repo() {  # origin URL'sinden OWNER/REPO
  local url path
  url="$(git config --get remote.origin.url)"
  case "$url" in
    git@github.com:*) path="${url#git@github.com:}" ;;
    ssh://git@github.com/*) path="${url#ssh://git@github.com/}" ;;
    https://github.com/*) path="${url#https://github.com/}" ;;
    *) die "origin bir GitHub deposu değil" ;;
  esac
  path="${path%.git}"
  [[ $path =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || die "origin deposu çözülemedi"
  printf '%s' "$path"
}

# WIP dalı: mevcut HEAD'den yeni wip/* dalı açar ve geçer. Çalışma ağacı ve index'e
# dokunulmaz (aynı commit), bu yüzden commit edilmemiş ve izlenmeyen dosyalar aynen kalır.
# Önceden stage edilmiş dosya, çakışma veya yarım merge/rebase/cherry-pick/revert
# (çoklu cherry-pick/revert'in sequencer ara durumu dahil) varsa durur. Git sorgu
# hataları boş sonuç sayılmaz.
cmd_branch_wip() {
  [[ $# -eq 1 ]] || usage
  local name=$1 sha out unmerged p path
  [[ $name == wip/?* ]] || die "WIP dal adı wip/ ile başlamalı: $name"
  valid_name "$name" || die "dal adı izinli biçimde değil: $name"
  current_branch >/dev/null
  sha="$(git rev-parse --verify --quiet HEAD^{commit})" || die "HEAD bir commit'e çözülmüyor"
  out="$(git status --porcelain --untracked-files=normal)" || die "git status başarısız"
  unmerged="$(git ls-files --unmerged)" || die "git ls-files başarısız"
  [[ -z $unmerged ]] || die "çakışmalı dosya var"
  for p in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply sequencer; do
    path="$(git rev-parse --git-path "$p")" || die "git rev-parse --git-path başarısız"
    [[ -n $path ]] || die "git rev-parse --git-path boş döndü ($p)"
    [[ ! -e $path ]] || die "yarım Git işlemi var ($p)"
  done
  git diff --cached --quiet || die "önceden stage edilmiş değişiklik var"
  git show-ref --verify --quiet "refs/heads/$name" && die "yerel dal zaten var: $name"
  git switch --no-guess --no-track -c "$name" "$sha"
  [[ -z $out ]] || echo "Commit edilmemiş değişiklikler $name dalına aynen taşındı."
}

cmd_branch() {
  if [[ ${1-} == --wip ]]; then shift; cmd_branch_wip "$@"; return; fi
  local switch=0
  if [[ ${1-} == --switch ]]; then switch=1; shift; fi
  [[ $# -eq 2 ]] || usage
  local name=$1 base=$2 sha
  valid_name "$name" || die "dal adı izinli biçimde değil: $name"
  valid_name "$base" || die "taban izinli biçimde değil: $base"
  require_clean
  git show-ref --verify --quiet "refs/heads/$name" && die "yerel dal zaten var: $name"
  sha="$(git rev-parse --verify --quiet --end-of-options "$base^{commit}")" \
    || die "taban bulunamadı: $base"
  if (( switch )); then
    git switch --no-guess --no-track --no-overwrite-ignore -c "$name" "$sha"
  else
    git branch --no-track "$name" "$sha"
    echo "Dal oluşturuldu: $name ($base, ${sha:0:12}); geçilmedi."
  fi
}

cmd_push() {
  [[ $# -eq 0 ]] || usage
  require_origin
  require_single_push_target
  local b remote merge
  b="$(current_branch)"
  remote="$(git config --get "branch.$b.remote" || true)"
  merge="$(git config --get "branch.$b.merge" || true)"
  if [[ -n $remote && $remote != origin ]] || [[ -n $merge && $merge != "refs/heads/$b" ]]; then
    die "dalın upstream'i başka hedefi gösteriyor ($remote $merge); hedef belirsiz"
  fi
  # Açık, + içermeyen refspec: force yok, etiket yok, yalnız bu dal.
  git push --no-follow-tags --recurse-submodules=no origin "refs/heads/$b:refs/heads/$b"
}

cmd_pr() {
  [[ $# -eq 3 ]] || usage
  local base=$1 title=$2 body=$3 b repo local_sha rsha
  valid_name "$base" || die "hedef dal izinli biçimde değil: $base"
  [[ -n ${title//[[:space:]]/} ]] || die "başlık boş"
  [[ -n ${body//[[:space:]]/} ]] || die "gövde boş"
  require_origin
  repo="$(github_repo)"
  b="$(current_branch)"
  [[ $b != "$base" ]] || die "mevcut dal ile hedef dal aynı: $b"
  local_sha="$(git rev-parse --verify HEAD)"
  rsha="$(remote_sha "$b")"
  [[ -n $rsha ]] || die "$b origin'e gönderilmemiş; PR için önce kullanıcı push istemeli"
  [[ $rsha == "$local_sha" ]] \
    || die "origin/$b yerel HEAD ile aynı değil; push kendiliğinden yapılmaz"
  [[ -n "$(remote_sha "$base")" ]] || die "hedef dal origin'de yok: $base"
  gh pr create --repo "$repo" --base "$base" --head "$b" --title "$title" --body "$body"
}

[[ $# -ge 1 ]] || usage
op=$1; shift
case "$op" in
  branch) cmd_branch "$@" ;;
  push) cmd_push "$@" ;;
  pr) cmd_pr "$@" ;;
  *) usage ;;
esac
