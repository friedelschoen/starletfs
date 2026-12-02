#ifndef _BOOTSTATUS_H_
#define _BOOTSTATUS_H_

#include "memory.h"
#include "types.h"

#define BOOTSTATUS_ADDR 0x13FFFFF8

enum {
	BOOTSTATUS_INIT = 0x00000000,
	BOOTSTATUS_READY = 0x53544653, /* STFS */
	BOOTSTATUS_PANIC = 0xFFFFFFFF
};

extern volatile u32 __bootstatus;

static inline void bootstatus_set(u32 status) {
	__bootstatus = status;
	dc_flushrange((void *) &__bootstatus, sizeof(u32));
}

#endif
