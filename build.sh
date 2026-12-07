#!/bin/bash
# Build AdGuard Home for rootless jailbroken iOS.
# Run from the repository root:  bash rootless-ios/build.sh
rm -rf ADG_HOME
git clone https://github.com/AdguardTeam/AdGuardHome ADG_HOME
python3 build_AdGuardHome_deb.py --src ADG_HOME --frontend --force
