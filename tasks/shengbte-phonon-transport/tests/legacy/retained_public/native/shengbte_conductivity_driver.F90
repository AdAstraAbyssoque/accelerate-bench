program shengbte_conductivity_driver
  use iso_fortran_env, only : int32, real64, output_unit, error_unit
  use, intrinsic :: ieee_arithmetic, only : ieee_is_finite
  use data, only : dp
  use config, only : nbands, nptk, nticks, T, V
#ifdef USE_SHENGBTE_REFERENCE
  use conductivity_reference, only : TConduct, TConductScalar, &
      CumulativeTConduct, CumulativeTConductOmega
#else
  use conductivity, only : TConduct, TConductScalar, &
      CumulativeTConduct, CumulativeTConductOmega
#endif
  implicit none

  character(len=16), parameter :: expected_magic = 'SBT_CONDUCT_V1__'
  character(len=16) :: magic
  character(len=4096) :: input_path
  integer(kind=int32) :: bands32, points32, ticks32, repetitions32
  integer :: unit, status, repetition, output_count
  real(kind=real64) :: base_temperature
  real(kind=dp), allocatable :: omega(:,:), velocity(:,:,:), response(:,:,:)
  real(kind=dp), allocatable :: work_omega(:,:), work_velocity(:,:,:), work_response(:,:,:)
  real(kind=dp), allocatable :: scalar_velocity(:,:), scalar_response(:,:)
  real(kind=dp), allocatable :: thermal(:,:,:), thermal_mode(:,:,:,:)
  real(kind=dp), allocatable :: thermal_scalar(:), mfp_ticks(:), frequency_ticks(:)
  real(kind=dp), allocatable :: mfp_results(:,:,:,:), frequency_results(:,:,:,:)
  real(kind=dp) :: tensor_sum, mode_sum, scalar_sum, mfp_sum, frequency_sum
  real(kind=dp) :: weighted_sum, maximum_abs, evolution

  call get_command_argument(1, input_path, status=status)
  if (status /= 0 .or. len_trim(input_path) == 0) call fail(2)
  open(newunit=unit, file=trim(input_path), access='stream', form='unformatted', &
      status='old', action='read', iostat=status)
  if (status /= 0) call fail(3)
  read(unit, iostat=status) magic, bands32, points32, ticks32, repetitions32, &
      base_temperature, V
  if (status /= 0 .or. magic /= expected_magic) call fail(4)
  if (bands32 < 2 .or. bands32 > 64 .or. points32 < 4 .or. points32 > 131072 &
      .or. ticks32 < 2 .or. ticks32 > 1024 .or. repetitions32 < 1 &
      .or. repetitions32 > 16 .or. .not. ieee_is_finite(base_temperature) &
      .or. .not. ieee_is_finite(V) .or. base_temperature <= 0.0_dp &
      .or. V <= 0.0_dp) call fail(5)

  nbands = int(bands32)
  nptk = int(points32)
  nticks = int(ticks32)
  allocate(omega(nbands,nptk), velocity(3,nbands,nptk), response(3,nbands,nptk))
  allocate(work_omega(nbands,nptk), work_velocity(3,nbands,nptk), &
      work_response(3,nbands,nptk))
  allocate(scalar_velocity(nbands,nptk), scalar_response(nbands,nptk))
  allocate(thermal(3,3,nbands), thermal_mode(3,3,nbands,nptk))
  allocate(thermal_scalar(nbands), mfp_ticks(nticks), frequency_ticks(nticks))
  allocate(mfp_results(3,3,nbands,nticks), frequency_results(3,3,nbands,nticks))
  read(unit, iostat=status) omega, velocity, response
  if (status /= 0) call fail(6)
  close(unit, status='delete', iostat=status)
  if (status /= 0) call fail(7)
  if (.not. all(ieee_is_finite(omega)) .or. .not. all(ieee_is_finite(velocity)) &
      .or. .not. all(ieee_is_finite(response)) .or. any(omega <= 0.0_dp)) call fail(8)

  tensor_sum = 0.0_dp
  mode_sum = 0.0_dp
  scalar_sum = 0.0_dp
  mfp_sum = 0.0_dp
  frequency_sum = 0.0_dp
  weighted_sum = 0.0_dp
  maximum_abs = 0.0_dp
  output_count = 0

  do repetition = 1, int(repetitions32)
    evolution = 1.0_dp + 1.0e-5_dp * real(repetition - 1, dp)
    T = base_temperature + 0.5_dp * real(mod(repetition - 1, 5), dp)
    work_omega = omega * evolution
    work_velocity = velocity * (2.0_dp - evolution)
    work_response = response * (1.0_dp + 2.0e-5_dp * real(repetition - 1, dp))
    scalar_velocity = work_velocity(1,:,:)
    scalar_response = work_response(1,:,:)

    call TConduct(work_omega, work_velocity, work_response, thermal, thermal_mode)
    call TConductScalar(work_omega, scalar_velocity, scalar_response, thermal_scalar)
    call CumulativeTConduct(work_omega, work_velocity, work_response, mfp_ticks, mfp_results)
    call CumulativeTConductOmega(work_omega, work_velocity, work_response, &
        frequency_ticks, frequency_results)

    if (.not. all(ieee_is_finite(thermal)) .or. &
        .not. all(ieee_is_finite(thermal_mode)) .or. &
        .not. all(ieee_is_finite(thermal_scalar)) .or. &
        .not. all(ieee_is_finite(mfp_ticks)) .or. &
        .not. all(ieee_is_finite(mfp_results)) .or. &
        .not. all(ieee_is_finite(frequency_ticks)) .or. &
        .not. all(ieee_is_finite(frequency_results))) call fail(9)

    tensor_sum = tensor_sum + sum(thermal)
    mode_sum = mode_sum + sum(thermal_mode)
    scalar_sum = scalar_sum + sum(thermal_scalar)
    mfp_sum = mfp_sum + sum(mfp_results)
    frequency_sum = frequency_sum + sum(frequency_results)
    weighted_sum = weighted_sum + weighted_projection(thermal_mode, mfp_results, &
        frequency_results, repetition)
    maximum_abs = max(maximum_abs, maxval(abs(thermal)), maxval(abs(thermal_mode)), &
        maxval(abs(thermal_scalar)), maxval(abs(mfp_results)), &
        maxval(abs(frequency_results)))
    output_count = output_count + size(thermal) + size(thermal_mode) + &
        size(thermal_scalar) + size(mfp_results) + size(frequency_results)
  end do

  write(output_unit,'(I0,7(1X,ES25.17E3))') output_count, tensor_sum, mode_sum, &
      scalar_sum, mfp_sum, frequency_sum, weighted_sum, maximum_abs

contains
  function weighted_projection(mode_values, mfp_values, frequency_values, rep) result(value)
    real(kind=dp), intent(in) :: mode_values(:,:,:,:), mfp_values(:,:,:,:), frequency_values(:,:,:,:)
    integer, intent(in) :: rep
    real(kind=dp) :: value
    integer :: band, point, tick

    value = 0.0_dp
    do point = 1, size(mode_values,4), max(1, size(mode_values,4) / 17)
      do band = 1, size(mode_values,3)
        value = value + mode_values(1 + mod(band + rep,3), 1 + mod(point,3), band, point) * &
            real(1 + band + 3 * point + 7 * rep, dp)
      end do
    end do
    do tick = 1, size(mfp_values,4)
      do band = 1, size(mfp_values,3)
        value = value + mfp_values(1 + mod(tick,3), 1 + mod(band,3), band, tick) * &
            real(1 + tick + 5 * band + 11 * rep, dp)
        value = value + frequency_values(1 + mod(band,3), 1 + mod(tick,3), band, tick) * &
            real(1 + 2 * tick + 3 * band + 13 * rep, dp)
      end do
    end do
  end function weighted_projection

  subroutine fail(code)
    integer, intent(in) :: code
    write(error_unit,'(A,I0)') 'shengbte_driver_error=', code
    stop 1
  end subroutine fail
end program shengbte_conductivity_driver
