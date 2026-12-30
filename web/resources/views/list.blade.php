@extends('layout')
@section('content')
<h1>{{ ucfirst($section) }}</h1>
<div class="muted">{{ count($rows) }} shown</div>
@if ($section === 'clients')
  <form class="search"><input type="search" name="q" value="{{ request('q') }}" placeholder="Search clients, then press Enter" aria-label="Search clients"></form>
@endif
<div class="card scroll">
<table>
  <thead><tr>@foreach ($columns as $c)<th>{{ ucfirst(str_replace('_', ' ', $c)) }}</th>@endforeach<th></th></tr></thead>
  <tbody>
  @forelse ($rows as $row)
    <tr>
      @foreach ($columns as $c)
        @php($v = $row[$c])
        <td dir="auto">
          @if ($c === 'status')
            <span class="pill {{ $v }}">{{ $v }}</span>
          @elseif ($c === 'source_url' && str_starts_with((string) $v, 'http'))
            <a href="{{ $v }}" target="_blank" rel="noopener noreferrer">{{ parse_url($v, PHP_URL_HOST) }}</a>
          @elseif ($c === 'last_run')
            @if ($v) <span class="pill {{ $v['status'] }}">{{ $v['status'] }}</span> @else <span class="muted">Not run yet</span> @endif
          @elseif ($v && str_ends_with($c, '_at'))
            {{ \Illuminate\Support\Carbon::parse($v)->format('j M Y, H:i') }}
          @elseif (is_bool($v))
            {{ $v ? 'Yes' : 'No' }}
          @elseif ($section === 'schedules' && $c === 'clients' && ! $v)
            All clients
          @elseif (is_array($v))
            {{ array_is_list($v) ? implode(', ', $v) : json_encode($v, JSON_UNESCAPED_UNICODE) }}
          @else
            {{ $v }}
          @endif
        </td>
      @endforeach
      <td>
        @if (in_array($section, ['clients', 'reports']))
          <a href="{{ route('show', [$section, $row['id']]) }}">Open</a>
        @elseif ($section === 'files')
          <a href="{{ route('download', $row['id']) }}">Download</a>
        @elseif ($section === 'schedules')
          <form method="post" action="{{ route('stop', $row['id']) }}" onsubmit="return confirm('Stop this schedule?')">
            @csrf @method('delete')
            <button class="danger">Stop</button>
          </form>
        @endif
      </td>
    </tr>
  @empty
    <tr><td colspan="{{ count($columns) + 1 }}" class="muted">Nothing here yet. Ask the agent in Chat to create something.</td></tr>
  @endforelse
  </tbody>
</table>
</div>
@endsection
