/* ---------------------------------------------------------------------------
 * Ghidra 11.0.1 - decompiler output (synthetic demo dataset for cppdecomp)
 *
 * Binary   : demo.exe (x86-64, image base 0x140000000)
 * Source   : examples/demo_project/src/*.cpp
 * Note     : this file emulates real Ghidra output: types are unknown, locals
 *            are named local_XX / iVarN, and some helpers lost their names.
 *            Use it to try the "import" backend without a decompiler:
 *
 *   cppdecomp run examples/demo_project/pseudo_c --backend import
 * ------------------------------------------------------------------------ */

/* WARNING: Removing unreachable block (ram,0x1400010a4) */

undefined4 crc32(void *param_1, undefined4 param_2)
{
  byte bVar1;
  uint uVar2;
  uint uVar3;
  uint uVar4;
  int iVar5;
  byte *pbVar6;

  uVar3 = 0xffffffff;
  pbVar6 = (byte *)param_1;
  if (param_2 != 0) {
    uVar4 = param_2;
    do {
      bVar1 = *pbVar6;
      pbVar6 = pbVar6 + 1;
      uVar3 = uVar3 ^ bVar1;
      iVar5 = 8;
      do {
        uVar2 = -(uint)((uVar3 & 1) != 0);
        uVar3 = uVar3 >> 1 ^ 0xedb88320 & uVar2;
        iVar5 = iVar5 + -1;
      } while (iVar5 != 0);
      uVar4 = uVar4 - 1;
    } while (uVar4 != 0);
  }
  return ~uVar3;
}

ulonglong trim(char *param_1)
{
  size_t sVar1;
  ulonglong uVar2;
  size_t sVar3;

  if (param_1 == (char *)0x0) {
    uVar2 = 0;
  }
  else {
    sVar1 = strlen(param_1);
    while ((sVar1 != 0 && (param_1[sVar1 - 1] == '\n' || param_1[sVar1 - 1] == '\r' ||
          (param_1[sVar1 - 1] == ' ' || param_1[sVar1 - 1] == '\t')))) {
      sVar1 = sVar1 - 1;
      param_1[sVar1] = '\0';
    }
    sVar3 = 0;
    while ((param_1[sVar3] == ' ' || param_1[sVar3] == '\t')) {
      sVar3 = sVar3 + 1;
    }
    if (sVar3 != 0) {
      memmove(param_1,param_1 + sVar3,(sVar1 - sVar3) + 1);
      sVar1 = sVar1 - sVar3;
    }
    uVar2 = sVar1;
  }
  return uVar2;
}

undefined4 parse_int(char *param_1, undefined4 param_2)
{
  ulonglong uVar1;
  char *local_18;

  if ((param_1 == (char *)0x0) || (*param_1 == '\0')) {
    return param_2;
  }
  local_18 = (char *)0x0;
  uVar1 = strtol(param_1,&local_18,10);
  if (local_18 == param_1) {
    return param_2;
  }
  if (uVar1 + 0x7fffffff > 0xfffffffe) {
    return param_2;
  }
  return (undefined4)uVar1;
}

void log_line(char *param_1, char *param_2)
{
  if (param_1 == (char *)0x0) {
    param_1 = "info";
  }
  if (param_2 == (char *)0x0) {
    param_2 = "";
  }
  printf("[%s] %s\n",param_1,param_2);
  return;
}

void FUN_140001520(longlong param_1)
{
  if (param_1 != 0) {
    *(undefined4 *)(param_1 + 0x600) = 0;
    memset((void *)param_1,0,0x600);
  }
  return;
}

undefined4 config_set(longlong param_1, char *param_2, char *param_3)
{
  undefined4 uVar1;
  int iVar2;
  longlong lVar3;

  if (((param_1 == 0) || (param_2 == (char *)0x0)) || (param_3 == (char *)0x0)) {
    return 0xffffffff;
  }
  iVar2 = 0;
  while( true ) {
    if (*(int *)(param_1 + 0x600) <= iVar2) {
      if (0xf < *(int *)(param_1 + 0x600)) {
        return 0xfffffffe;
      }
      lVar3 = (longlong)iVar2 * 0x60 + param_1;
      strncpy((char *)(lVar3 + 0x20),param_3,0x3f);
      *(undefined1 *)(lVar3 + 0x5f) = 0;
      strncpy((char *)lVar3,param_2,0x1f);
      *(undefined1 *)(lVar3 + 0x1f) = 0;
      iVar2 = iVar2 + 1;
      *(int *)(param_1 + 0x600) = iVar2;
      uVar1 = 0;
      break;
    }
    if (strcmp((char *)((longlong)iVar2 * 0x60 + param_1),param_2) == 0) {
      lVar3 = (longlong)iVar2 * 0x60 + param_1;
      strncpy((char *)(lVar3 + 0x20),param_3,0x3f);
      *(undefined1 *)(lVar3 + 0x5f) = 0;
      uVar1 = 0;
      break;
    }
    iVar2 = iVar2 + 1;
  }
  return uVar1;
}

longlong config_get(longlong param_1, char *param_2)
{
  int iVar1;
  longlong lVar2;

  if ((param_1 != 0) && (param_2 != (char *)0x0)) {
    iVar1 = 0;
    while (iVar1 < *(int *)(param_1 + 0x600)) {
      lVar2 = (longlong)iVar1 * 0x60 + param_1;
      if (strcmp((char *)lVar2,param_2) == 0) {
        return lVar2 + 0x20;
      }
      iVar1 = iVar1 + 1;
    }
  }
  return 0;
}

undefined4 config_load(longlong param_1, char *param_2)
{
  FILE *pFVar1;
  char *pcVar2;
  int iVar3;
  char local_68 [96];

  if ((param_1 == 0) || (param_2 == (char *)0x0)) {
    return 0xffffffff;
  }
  pFVar1 = fopen(param_2,"r");
  if (pFVar1 == (FILE *)0x0) {
    return 0xfffffffd;
  }
  iVar3 = 0;
  while (pcVar2 = fgets(local_68,0x60,pFVar1), pcVar2 != (char *)0x0) {
    trim(local_68);
    if ((local_68[0] != '\0') && ((local_68[0] != '#' && (local_68[0] != ';')))) {
      pcVar2 = strchr(local_68,0x3d);
      if (pcVar2 != (char *)0x0) {
        *pcVar2 = '\0';
        trim(local_68);
        trim(pcVar2 + 1);
        if ((local_68[0] != '\0') && (iVar3 = config_set(param_1,local_68,pcVar2 + 1), iVar3 == 0)) {
          iVar3 = iVar3 + 1;
        }
      }
    }
  }
  fclose(pFVar1);
  return iVar3;
}

void FUN_140001b90(undefined8 param_1, char *param_2, undefined4 param_3)
{
  int iVar1;
  undefined8 uVar2;
  char local_128 [272];

  snprintf(local_128,0x100,"config: %s, entries: %d (loaded %d)",param_2,*(undefined4 *)(param_1 + 0x600),param_3);
  log_line("info",local_128);
  iVar1 = 0;
  while (iVar1 < *(int *)(param_1 + 0x600)) {
    uVar2 = (undefined8)iVar1 * 0x60 + param_1;
    snprintf(local_128,0x100,"%s = %s",uVar2,uVar2 + 0x20);
    log_line("cfg",local_128);
    iVar1 = iVar1 + 1;
  }
  return;
}

undefined4 main(int param_1, longlong param_2)
{
  int iVar1;
  int iVar2;
  undefined4 uVar3;
  char *pcVar4;
  undefined4 local_640 [400];

  pcVar4 = (char *)0x0;
  if (1 < param_1) {
    pcVar4 = *(char **)(param_2 + 8);
  }
  if (pcVar4 == (char *)0x0) {
    pcVar4 = "app.ini";
  }
  FUN_140001520((longlong)local_640);
  iVar1 = config_load((longlong)local_640,pcVar4);
  if (iVar1 < 0) {
    log_line("warn","cannot read config, using defaults");
    config_set((longlong)local_640,"port","8080");
    config_set((longlong)local_640,"verbose","1");
    config_set((longlong)local_640,"name","demo");
  }
  iVar2 = parse_int((char *)config_get((longlong)local_640,"port"),0x1f90);
  uVar3 = parse_int((char *)config_get((longlong)local_640,"verbose"),0);
  FUN_140001b90((longlong)local_640,pcVar4,iVar1);
  snprintf((char *)local_640,0x80,"listening on port %d (verbose=%d, crc=%08X)",iVar2,uVar3,
           crc32(local_640,0));
  log_line("net",(char *)local_640);
  return (undefined4)(iVar2 > 0);
}
