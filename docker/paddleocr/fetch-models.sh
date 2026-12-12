#!/bin/sh
# Run on the build host. The worker itself needs no model hub access.
set -eu
cd "$(dirname "$0")"
check() {
    if command -v sha256sum >/dev/null; then
        sha256sum -c -
    else
        shasum -a 256 -c -
    fi
}
fetch() {
    dir="models/PP-OCRv6_medium_$1"
    mkdir -p "$dir"
    file="$dir/inference.$3"
    if [ -f "$file" ] && echo "$4  $file" | check >/dev/null; then
        return
    fi
    curl -fsSL --retry 3 "https://huggingface.co/PaddlePaddle/PP-OCRv6_medium_$1/resolve/$2/inference.$3" -o "$file.part"
    echo "$4  $file.part" | check
    mv "$file.part" "$file"
}
det=8e0f56fb2ef86b461d99cfc7ac5c137738985f61
rec=e5a92bcbc5cc1b494628e458d267778f0704fd7c
fetch det "$det" json 0f1a7ec35da36173529c7a60238b7f7919e3831929c3f700ad90ad4896adecd5
fetch det "$det" yml 7298d5ead546584af2504d03355f881ac7a7bc0eb1e282d3e159277c1d0af871
fetch det "$det" pdiparams 85218d2e3d98f5a21c58b4220627be923a97aee5db3cc71f39536ab31ac53960
fetch rec "$rec" json 0b2e25e990bd072f1bf77d59d67d508bce6c4bd44af6624e0fb27d6da2cd00e8
fetch rec "$rec" yml 991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129
fetch rec "$rec" pdiparams 1b01c79a914587933f615569e75de54f2e638ebb5d3f3b3c1b38c24ede8c7319
