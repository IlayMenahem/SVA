#!/bin/sh
# remote_check.sh: run check.tcl for every job of a batch and print the verdicts. Started by
# run_check.sh.
#
#   sh remote_check.sh <work>
#
# <work> holds the shipped tree and the batch in cert/: job N is line N of cert/jobs,
# "<setup> [NAME=VALUE]...", with its certificate in cert/<N>/certificate.tcl. <setup> is the
# benchmark setup script, relative to <work>; each NAME=VALUE is exported to it. The jobs run
# at the same time, each Jasper with a clean environment and its home in <work>/run/<N>. Every
# verdict of the batch is FAIL when a shipped file changed during the checks, or when this user
# has a process outside this ssh session, a cron entry or an at job on the host before or after
# them.
set -euf

JG=/tools/cadence2425/JASPER/jasper_2024.06p002/bin/jg
SYSTEM_PROCESSES='^(systemd|.sd-pam.|sshd|pulseaudio|dbus-daemon)$'
work=$1

files() {
    find "$work" -type f ! -path "$work/run/*" | LC_ALL=C sort | xargs sha256sum
}

others() {
    ps -u "$(id -un)" -o sid=,comm= | awk -v allowed="$SYSTEM_PROCESSES" \
        -v own="$(ps -o sid= -p $$ | tr -d ' ')" '$1 != own && $2 !~ allowed'
    crontab -l 2> /dev/null || true
    atq
}

mkdir "$work/run"
nl -b a -w 1 -s ' ' "$work/cert/jobs" > "$work/run/jobs"
before=$(files)
busy=$(others)
while read -r number setup settings; do
    mkdir "$work/run/$number"
    (cd "$work/run/$number" && env -i HOME="$PWD" PATH=/usr/bin:/bin \
        CDS_LIC_FILE="$CDS_LIC_FILE" CHECK_ROOT="$work" CHECK_SETUP="$work/$setup" \
        CHECK_CERT="$work/cert/$number/certificate.tcl" $settings \
        "$JG" -batch -proj jgproj -tcl "$work/harness/proof-check/check.tcl" \
        < /dev/null > jg.log 2>&1) &
done < "$work/run/jobs"
wait
void=$([ -z "$busy$(others)" ] || echo "this user has other processes or scheduled jobs on the host")
[ "$before" = "$(files)" ] || void="a shipped file changed during the check"

while read -r number setup settings; do
    echo "CHECK $number $setup $settings"
    if [ -n "$void" ]; then
        echo "VERDICT FAIL $void"
    elif [ -f "$work/run/$number/verdict.txt" ]; then
        cat "$work/run/$number/verdict.txt"
    else
        echo "VERDICT FAIL the checker stopped without a verdict"
    fi
done < "$work/run/jobs"
