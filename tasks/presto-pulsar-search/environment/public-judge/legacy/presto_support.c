#include "presto.h"

fcomplex *gen_cvect(long count)
{
    if (count <= 0 || (unsigned long) count > SIZE_MAX / sizeof(fcomplex))
        return NULL;
    return calloc((size_t) count, sizeof(fcomplex));
}

float *gen_fvect(long count)
{
    if (count <= 0 || (unsigned long) count > SIZE_MAX / sizeof(float))
        return NULL;
    return calloc((size_t) count, sizeof(float));
}

void vect_free(void *pointer)
{
    free(pointer);
}
