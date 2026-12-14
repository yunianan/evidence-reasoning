const DOCTOR_AVATAR = new URL('../assets/avatars/openmoji-doctor.svg', import.meta.url).href;
const PATIENT_AVATAR = new URL('../assets/avatars/openmoji-patient.svg', import.meta.url).href;

export default function ChatAvatar({
  role, welcome = false,
}: {
  role: 'doctor' | 'patient';
  welcome?: boolean;
}) {
  const doctor = role === 'doctor';
  const size = welcome ? 'h-9 w-9' : 'mt-0.5 h-8 w-8';
  const colors = doctor
    ? 'border-[#C3D1E4] bg-white ring-2 ring-[rgba(26,58,92,0.14)]'
    : 'border-[#C9D9F2] bg-[#E8F0FD]';

  return (
    <span aria-hidden="true" className={`flex shrink-0 items-center justify-center rounded-full border p-0.5 ${size} ${colors}`}>
      <img alt="" src={doctor ? DOCTOR_AVATAR : PATIENT_AVATAR} className="h-full w-full object-contain" />
    </span>
  );
}
