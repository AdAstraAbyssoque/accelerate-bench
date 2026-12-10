/* Editable full-application matrix input and complete distributed solution I/O.
 * This product includes software developed at the University of Tennessee,
 * Knoxville, Innovative Computing Laboratory. */
#include <stdint.h>
#include <string.h>
#include <math.h>

static void workflow_fail(HPL_T_grid *grid, const char *reason) {
    fprintf(stderr, "application protocol: %s\n", reason);
    MPI_Abort(grid->all_comm, 91);
}
static uint64_t workflow_uint(FILE *f, unsigned size, HPL_T_grid *grid) {
    uint64_t value=0;
    unsigned i;
    for(i=0;i<size;i++) {
        int next=fgetc(f);
        if(next==EOF) workflow_fail(grid,"truncated input");
        value|=((uint64_t)(unsigned char)next)<<(8*i);
    }
    return value;
}
static double workflow_double(FILE *f,HPL_T_grid *grid) {
    uint64_t bits=workflow_uint(f,8,grid);
    double value;
    memcpy(&value,&bits,8);
    if(!isfinite(value)) workflow_fail(grid,"nonfinite input");
    return value;
}
static void workflow_write_uint(FILE *f,uint64_t value,unsigned size) {
    unsigned i;
    for(i=0;i<size;i++) fputc((int)((value>>(8*i))&255),f);
}
static int workflow_load(HPL_T_grid *grid,int n,int nb,double *a,int lda) {
    const char *path=getenv("HPL_APPLICATION_INPUT");
    FILE *f;
    char magic[8];
    int p,q,row,col,mp,nq,i,j;
    double *matrix;
    if(!path) return 0;
    if(n<128 || n>1536) workflow_fail(grid,"matrix order");
    f=fopen(path,"rb");
    if(!f) workflow_fail(grid,"input unavailable");
    if(fread(magic,1,8,f)!=8 || memcmp(magic,"HPLIN001",8)) workflow_fail(grid,"input version");
    if(workflow_uint(f,4,grid)!=(uint64_t)n || workflow_uint(f,4,grid)!=1) workflow_fail(grid,"input shape");
    matrix=(double*)malloc((size_t)n*(n+1)*sizeof(double));
    if(!matrix) workflow_fail(grid,"matrix allocation");
    for(i=0;i<n;i++) for(j=0;j<n+1;j++) matrix[(size_t)i*(n+1)+j]=workflow_double(f,grid);
    if(fgetc(f)!=EOF) workflow_fail(grid,"trailing input");
    fclose(f);
    HPL_grid_info(grid,&p,&q,&row,&col);
    mp=HPL_numroc(n,nb,nb,row,0,p);
    nq=HPL_numroc(n+1,nb,nb,col,0,q);
    for(j=0;j<nq;j++) {
        int global_j=HPL_indxl2g(j,nb,nb,col,0,q);
        for(i=0;i<mp;i++) {
            int global_i=HPL_indxl2g(i,nb,nb,row,0,p);
            a[(size_t)j*lda+i]=matrix[(size_t)global_i*(n+1)+global_j];
        }
    }
    free(matrix);
    return 1;
}
static void workflow_export(HPL_T_grid *grid,int n,int nb,const double *x) {
    const char *path=getenv("HPL_APPLICATION_OUTPUT");
    int p,q,row,col,nq,i,rank;
    double *local,*global;
    FILE *f;
    if(!path) return;
    HPL_grid_info(grid,&p,&q,&row,&col);
    MPI_Comm_rank(grid->all_comm,&rank);
    local=(double*)calloc((size_t)n,sizeof(double));
    global=(double*)calloc((size_t)n,sizeof(double));
    if(!local || !global) workflow_fail(grid,"solution allocation");
    nq=HPL_numroc(n,nb,nb,col,0,q);
    if(row==0) for(i=0;i<nq;i++) {
        int global_i=HPL_indxl2g(i,nb,nb,col,0,q);
        if(!isfinite(x[i])) workflow_fail(grid,"nonfinite solution");
        local[global_i]=x[i];
    }
    MPI_Reduce(local,global,n,MPI_DOUBLE,MPI_SUM,0,grid->all_comm);
    if(rank==0) {
        f=fopen(path,"wb");
        if(!f) workflow_fail(grid,"output unavailable");
        fwrite("HPLOUT01",1,8,f);
        workflow_write_uint(f,(uint64_t)n,4);
        workflow_write_uint(f,1,4);
        for(i=0;i<n;i++) {
            uint64_t bits;
            memcpy(&bits,&global[i],8);
            workflow_write_uint(f,bits,8);
        }
        if(fclose(f)) workflow_fail(grid,"output write");
    }
    free(local);free(global);
}
