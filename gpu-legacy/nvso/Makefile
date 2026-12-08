# Dual: GNU make (Linux box) builds tools/; FreeBSD bsd.kmod.mk for kmod on angel.
# On angel for the module: make -f Makefile.kmod  (or `make kmod` if bsd.kmod.mk present)

.PHONY: all clean tools kmod depend smoke

CFLAGS ?= -O2 -Wall -Wextra
NVSO_CPPFLAGS = -Iinclude

all: tools

tools: tools/nvsoctl tools/nvso_stage2_sim

tools/nvsoctl: tools/nvsoctl.c include/nvso.h include/nvso_ioctl.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(NVSO_CPPFLAGS) -o $@ tools/nvsoctl.c

tools/nvso_stage2_sim: tools/nvso_stage2_sim.c include/nvso.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(NVSO_CPPFLAGS) -o $@ tools/nvso_stage2_sim.c

kmod:
	@if [ -f /usr/share/mk/bsd.kmod.mk ]; then \
	  echo "Use: make -f Makefile.kmod"; \
	  $(MAKE) -f Makefile.kmod; \
	else \
	  echo "nvso: kmod skipped (no bsd.kmod.mk — run Makefile.kmod on FreeBSD angel)"; \
	fi

depend:
	@true

# Userspace smoke only. Does not build or load nvso.ko.
smoke:
	sh smoke-userspace.sh

clean:
	rm -f tools/nvsoctl tools/nvso_stage2_sim nvso.ko *.o sys/*.o
