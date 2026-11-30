#include <stdint.h>
typedef int UErrorCode;
#define FAIL(e) do{ if(e && *e<=0) *e=4; }while(0)
__declspec(dllexport) void UCNV_FROM_U_CALLBACK_SUBSTITUTE(void){}
__declspec(dllexport) void UCNV_TO_U_CALLBACK_SUBSTITUTE(void){}
__declspec(dllexport) void ucnv_cbFromUWriteUChars(void*a,const void**b,const void*c,int32_t d,UErrorCode*e){FAIL(e);}
__declspec(dllexport) void ucnv_cbToUWriteUChars(void*a,const void*b,int32_t c,int32_t d,UErrorCode*e){FAIL(e);}
__declspec(dllexport) void ucnv_close(void*c){}
__declspec(dllexport) int32_t ucnv_countAvailable(void){return 0;}
__declspec(dllexport) int32_t ucnv_fromUCountPending(const void*c,UErrorCode*e){FAIL(e);return 0;}
__declspec(dllexport) void ucnv_fromUnicode(void*c,char**t,const char*tl,const void**s,const void*sl,int32_t*o,char f,UErrorCode*e){FAIL(e);}
__declspec(dllexport) const char* ucnv_getAvailableName(int32_t n){return 0;}
__declspec(dllexport) void ucnv_getFromUCallBack(const void*c,void**a,const void**b){if(a)*a=0;if(b)*b=0;}
__declspec(dllexport) int8_t ucnv_getMaxCharSize(const void*c){return 1;}
__declspec(dllexport) const char* ucnv_getName(const void*c,UErrorCode*e){FAIL(e);return 0;}
__declspec(dllexport) const char* ucnv_getStandardName(const char*n,const char*s,UErrorCode*e){FAIL(e);return 0;}
__declspec(dllexport) void ucnv_getToUCallBack(const void*c,void**a,const void**b){if(a)*a=0;if(b)*b=0;}
__declspec(dllexport) void* ucnv_open(const char*n,UErrorCode*e){FAIL(e);return 0;}
__declspec(dllexport) void ucnv_reset(void*c){}
__declspec(dllexport) void ucnv_setFromUCallBack(void*c,void*a,const void*b,void**d,const void**f,UErrorCode*e){FAIL(e);}
__declspec(dllexport) void ucnv_setToUCallBack(void*c,void*a,const void*b,void**d,const void**f,UErrorCode*e){FAIL(e);}
__declspec(dllexport) int32_t ucnv_toUCountPending(const void*c,UErrorCode*e){FAIL(e);return 0;}
__declspec(dllexport) void ucnv_toUnicode(void*c,void**t,const void*tl,const char**s,const char*sl,int32_t*o,char f,UErrorCode*e){FAIL(e);}
