#!/usr/bin/env bash

# Launch the bulk download from a scalingo container.
# The download list is built inside the container from the latest augdt
# export found in the storage, then passed to download_cpro which skips
# exports/zips already present (md5 + zip-presence checks).
#
# Modes:
#   ej         (default) (EJ, SERVICES) couples from the augdt
#   reference  missing invoice references (FACTURE_NUM) from the augdt,
#              searched with --ignore-payment-state (missing invoices are
#              not necessarily in "Mise en paiement"). When nothing is
#              missing, no list file is written and the download is skipped.

set -euo pipefail

usage() {
    echo "Usage: $0 <jsessionid> <app> [--mode ej|reference] [--skip-tuples N]" >&2
    exit 1
}

MODE="ej"
SKIP_TUPLES=""
JSESSIONID_ARG=""
APP=""

while [ "$#" -gt 0 ]; do
    case "$1" in
        --mode)
            [ "$#" -ge 2 ] || usage
            MODE="$2"
            shift 2
            ;;
        --skip-tuples)
            [ "$#" -ge 2 ] || usage
            SKIP_TUPLES="$2"
            shift 2
            ;;
        -*)
            usage
            ;;
        *)
            if [ -z "$JSESSIONID_ARG" ]; then
                JSESSIONID_ARG="$1"
            elif [ -z "$APP" ]; then
                APP="$1"
            else
                usage
            fi
            shift
            ;;
    esac
done

[ -n "$JSESSIONID_ARG" ] && [ -n "$APP" ] || usage

case "$MODE" in
    ej)
        LIST_FILE="liste_telechargement.csv"
        BUILD_CMD="python -m gesec.data.sync.build_download_list_from_storage --output /tmp/uploads/${LIST_FILE}"
        EXTRA_ARGS=""
        ;;
    reference)
        LIST_FILE="liste_telechargement_missing.csv"
        BUILD_CMD="python -m gesec.data.sync.build_missing_reference_download_list --from-storage --output /tmp/uploads/${LIST_FILE}"
        EXTRA_ARGS="--ignore-payment-state"
        ;;
    *)
        usage
        ;;
esac

export JSESSIONID="$JSESSIONID_ARG"

TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
LOG_DIR="../logs"
LOG_DIR_PATH="${LOG_DIR}/${LIST_FILE}"
mkdir -p "$LOG_DIR_PATH"
LOG_FILE="${LOG_DIR_PATH}/log_${TIMESTAMP}.txt"

DOWNLOAD_ARGS="--start 2026-01-01 --end 2026-12-31 --input-file /tmp/uploads/${LIST_FILE} ${EXTRA_ARGS}"
if [ -n "$SKIP_TUPLES" ]; then
    DOWNLOAD_ARGS="${DOWNLOAD_ARGS} --skip-tuples ${SKIP_TUPLES}"
fi

export CMD="JSESSIONID=${JSESSIONID} ${BUILD_CMD} && if [ -f /tmp/uploads/${LIST_FILE} ]; then JSESSIONID=${JSESSIONID} python -m gesec.data.sync.download_cpro ${DOWNLOAD_ARGS}; else echo 'Liste vide : aucun telechargement.'; fi"
export APP

exec script -a "$LOG_FILE" -c 'scalingo-betagouv --app "$APP" run --detached --size L "$CMD"'
