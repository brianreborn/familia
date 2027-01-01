#!/bin/sh
# familia_android_tools_hook BIND
# Generated launchers source this after scripts/tools_persist.py decide.
# That module already grants the full tool set on a loopback bind for every
# type except decision, embed, diffusion, guardian, pentest, and defender.
# This hook must not append --tools again. The Android tool-call fix can
# land in this function without adding a second grant.
familia_android_tools_hook() {
  return 0
}
