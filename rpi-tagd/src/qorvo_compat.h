/* Qorvo DW3000/QM33 ドライバ（deca_device_api）のバージョン差を吸収する定義。
 *
 * !!! 要確認 !!!
 * M5Stamp-UWB のドライバ、または Qorvo の DW3_QM33 SDK のどちらを使うかで、
 * 関数名・マクロ名が少し違う。ドライバを third_party/ に置いたら、ここをビルドが通るように合わせる。
 *
 *  - 新しいAPI（dwt_probe() があるもの）: DWT_API_PROBE を 1 にする
 *  - 古いAPI（writetospi()/readfromspi() をグローバル関数で用意するもの）: 0 にする
 */
#pragma once
#include "deca_device_api.h"

#ifndef DWT_API_PROBE
#define DWT_API_PROBE 1
#endif

/* 受信ステータス（SYS_STATUS レジスタ） */
#ifndef QC_SYS_STATUS_ID
#  ifdef SYS_STATUS_ID
#    define QC_SYS_STATUS_ID SYS_STATUS_ID
#  endif
#endif
#ifndef QC_RXFCG
#  if defined(DWT_INT_RXFCG_BIT_MASK)
#    define QC_RXFCG DWT_INT_RXFCG_BIT_MASK
#  elif defined(SYS_STATUS_RXFCG_BIT_MASK)
#    define QC_RXFCG SYS_STATUS_RXFCG_BIT_MASK
#  endif
#endif
#ifndef QC_RX_ERRS
#  if defined(SYS_STATUS_ALL_RX_ERR)
#    define QC_RX_ERRS (SYS_STATUS_ALL_RX_ERR | SYS_STATUS_ALL_RX_TO)
#  endif
#endif

/* 受信フレーム長 */
#ifndef QC_FRAME_LEN
#  if defined(RX_FINFO_RXFLEN_BIT_MASK)
#    define QC_FRAME_LEN() (dwt_read32bitreg(RX_FINFO_ID) & RX_FINFO_RXFLEN_BIT_MASK)
#  elif defined(RXFLEN_MASK)
#    define QC_FRAME_LEN() (dwt_read32bitreg(RX_FINFO_ID) & RXFLEN_MASK)
#  else
#    define QC_FRAME_LEN() dwt_getframelength()
#  endif
#endif

/* IRQピンに出す割り込み要因（受信成功＋受信エラー） */
#ifndef QC_SETINTERRUPT
#  if defined(DWT_INT_RXFCG_BIT_MASK) && defined(DWT_INT_RXPHE_BIT_MASK)
#    define QC_SETINTERRUPT()                                                                            \
        dwt_setinterrupt(DWT_INT_RXFCG_BIT_MASK | DWT_INT_RXPHE_BIT_MASK | DWT_INT_RXFCE_BIT_MASK |       \
                             DWT_INT_RXFSL_BIT_MASK | DWT_INT_RXSTO_BIT_MASK | DWT_INT_ARFE_BIT_MASK |    \
                             DWT_INT_CIAERR_BIT_MASK,                                                    \
                         0, DWT_ENABLE_INT)
#  else
#    define QC_SETINTERRUPT()                                                                            \
        dwt_setinterrupt(SYS_ENABLE_LO_RXFCG_ENABLE_BIT_MASK | SYS_ENABLE_LO_RXPHE_ENABLE_BIT_MASK |     \
                             SYS_ENABLE_LO_RXFCE_ENABLE_BIT_MASK | SYS_ENABLE_LO_RXFSL_ENABLE_BIT_MASK | \
                             SYS_ENABLE_LO_RXSTO_ENABLE_BIT_MASK | SYS_ENABLE_LO_ARFE_ENABLE_BIT_MASK |  \
                             SYS_ENABLE_LO_CIAERR_ENABLE_BIT_MASK,                                       \
                         0, DWT_ENABLE_INT)
#  endif
#endif
