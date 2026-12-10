! Standalone extraction of the recurrence in NEMO 5.0.2
! src/OCE/TRA/traadv_fct.F90::tridia_solver.
!
! NEMO/OCE 5.0 is governed by the CeCILL license. See the source lock and
! task-local SOURCE_NOTES.md for the exact upstream revision and notice.
module nemo_tridia_kernel
   use, intrinsic :: iso_c_binding, only : c_double, c_int
   implicit none
contains
   subroutine nemo_tridia_solve(ncol, nlev, klev, pD, pU, pL, pRHS, pt_out, zwt) bind(C)
      integer(c_int), value, intent(in) :: ncol, nlev, klev
      real(c_double), intent(in) :: pD(ncol,nlev), pU(ncol,nlev), pL(ncol,nlev)
      real(c_double), intent(in) :: pRHS(ncol,nlev)
      real(c_double), intent(out) :: pt_out(ncol,nlev)
      real(c_double), intent(out) :: zwt(ncol,nlev)
      integer :: ji, jk, kstart, kend

      kstart = 1 + klev
      kend = nlev - 1

      do ji = 1, ncol
         zwt(ji,kstart) = pD(ji,kstart)
      end do
      do jk = kstart + 1, kend
         do ji = 1, ncol
            zwt(ji,jk) = pD(ji,jk) - pL(ji,jk) * pU(ji,jk-1) / zwt(ji,jk-1)
         end do
      end do

      do ji = 1, ncol
         pt_out(ji,kstart) = pRHS(ji,kstart)
      end do
      do jk = kstart + 1, kend
         do ji = 1, ncol
            pt_out(ji,jk) = pRHS(ji,jk) - pL(ji,jk) / zwt(ji,jk-1) * pt_out(ji,jk-1)
         end do
      end do

      do ji = 1, ncol
         pt_out(ji,kend) = pt_out(ji,kend) / zwt(ji,kend)
      end do
      do jk = kend - 1, kstart, -1
         do ji = 1, ncol
            pt_out(ji,jk) = (pt_out(ji,jk) - pU(ji,jk) * pt_out(ji,jk+1)) / zwt(ji,jk)
         end do
      end do
   end subroutine nemo_tridia_solve
end module nemo_tridia_kernel
