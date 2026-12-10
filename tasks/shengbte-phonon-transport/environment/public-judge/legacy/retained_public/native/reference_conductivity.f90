! Independent host reference for the equations in ShengBTE Src/conductivity.f90.
module conductivity_reference
  use config
  use data, only : dp, hbar, kb
  implicit none
contains

  subroutine TConduct(omega, velocity, F_n, thermal, thermal_mode)
    real(kind=dp), intent(in) :: omega(nbands,nptk)
    real(kind=dp), intent(in) :: velocity(3,nbands,nptk), F_n(3,nbands,nptk)
    real(kind=dp), intent(out) :: thermal(3,3,nbands)
    real(kind=dp), intent(out) :: thermal_mode(3,3,nbands,nptk)
    real(kind=dp) :: bose, scale
    integer :: q, band, d1, d2

    thermal = 0.0_dp
    thermal_mode = 0.0_dp
    do q = 2, nptk
      do band = 1, nbands
        bose = 1.0_dp / (exp(hbar * omega(band,q) / (kb * T)) - 1.0_dp)
        do d2 = 1, 3
          do d1 = 1, 3
            thermal_mode(d1,d2,band,q) = bose * (bose + 1.0_dp) * &
                omega(band,q) * velocity(d1,band,q) * F_n(d2,band,q)
            thermal(d1,d2,band) = thermal(d1,d2,band) + &
                thermal_mode(d1,d2,band,q)
          end do
        end do
      end do
    end do
    scale = 1.0e21_dp * hbar**2 / (kb * T * T * V * nptk)
    thermal = thermal * scale
    thermal_mode = thermal_mode * scale
  end subroutine TConduct

  subroutine TConductScalar(omega, velocity, F_n, thermal)
    real(kind=dp), intent(in) :: omega(nbands,nptk)
    real(kind=dp), intent(in) :: velocity(nbands,nptk), F_n(nbands,nptk)
    real(kind=dp), intent(out) :: thermal(nbands)
    real(kind=dp) :: bose, scale
    integer :: q, band

    thermal = 0.0_dp
    do q = 2, nptk
      do band = 1, nbands
        bose = 1.0_dp / (exp(hbar * omega(band,q) / (kb * T)) - 1.0_dp)
        thermal(band) = thermal(band) + bose * (bose + 1.0_dp) * &
            omega(band,q) * velocity(band,q) * F_n(band,q)
      end do
    end do
    scale = 1.0e21_dp * hbar**2 / (kb * T * T * V * nptk)
    thermal = thermal * scale
  end subroutine TConductScalar

  subroutine CumulativeTConduct(omega, velocity, F_n, ticks, results)
    real(kind=dp), intent(in) :: omega(nbands,nptk)
    real(kind=dp), intent(in) :: velocity(3,nbands,nptk), F_n(3,nbands,nptk)
    real(kind=dp), intent(out) :: ticks(nticks), results(3,3,nbands,nticks)
    real(kind=dp) :: bose, contribution(3,3), mean_free_path, norm, scale
    integer :: q, band, tick, d1, d2

    do tick = 1, nticks
      ticks(tick) = 10.0_dp**(8.0_dp * (real(tick,dp) - 1.0_dp) / &
          (real(nticks,dp) - 1.0_dp) - 2.0_dp)
    end do
    results = 0.0_dp
    do q = 2, nptk
      do band = 1, nbands
        bose = 1.0_dp / (exp(hbar * omega(band,q) / (kb * T)) - 1.0_dp)
        norm = sqrt(sum(velocity(:,band,q) * velocity(:,band,q)))
        mean_free_path = sum(F_n(:,band,q) * velocity(:,band,q)) / &
            ((omega(band,q) + 1.0e-12_dp) * norm)
        do d2 = 1, 3
          do d1 = 1, 3
            contribution(d1,d2) = bose * (bose + 1.0_dp) * &
                omega(band,q) * velocity(d1,band,q) * F_n(d2,band,q)
          end do
        end do
        do tick = 1, nticks
          if (ticks(tick) > mean_free_path) then
            results(:,:,band,tick) = results(:,:,band,tick) + contribution
          end if
        end do
      end do
    end do
    scale = 1.0e21_dp * hbar**2 / (kb * T * T * V * nptk)
    results = results * scale
  end subroutine CumulativeTConduct

  subroutine CumulativeTConductOmega(omega, velocity, F_n, ticks, results)
    real(kind=dp), intent(in) :: omega(nbands,nptk)
    real(kind=dp), intent(in) :: velocity(3,nbands,nptk), F_n(3,nbands,nptk)
    real(kind=dp), intent(out) :: ticks(nticks), results(3,3,nbands,nticks)
    real(kind=dp) :: bose, contribution(3,3), minimum, maximum, scale
    integer :: q, band, tick, d1, d2

    minimum = 1.0e10_dp
    maximum = -1.0e10_dp
    do q = 1, nptk
      do band = 1, nbands
        minimum = min(minimum, omega(band,q))
        maximum = max(maximum, omega(band,q))
      end do
    end do
    maximum = maximum * 1.1_dp
    do tick = 1, nticks
      ticks(tick) = minimum + (maximum - minimum) * tick / nticks
    end do
    results = 0.0_dp
    do q = 2, nptk
      do band = 1, nbands
        bose = 1.0_dp / (exp(hbar * omega(band,q) / (kb * T)) - 1.0_dp)
        do d2 = 1, 3
          do d1 = 1, 3
            contribution(d1,d2) = bose * (bose + 1.0_dp) * &
                omega(band,q) * velocity(d1,band,q) * F_n(d2,band,q)
          end do
        end do
        do tick = 1, nticks
          if (ticks(tick) > omega(band,q)) then
            results(:,:,band,tick) = results(:,:,band,tick) + contribution
          end if
        end do
      end do
    end do
    scale = 1.0e21_dp * hbar**2 / (kb * T * T * V * nptk)
    results = results * scale
  end subroutine CumulativeTConductOmega
end module conductivity_reference
