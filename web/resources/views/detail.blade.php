@extends('layout')
@section('content')
<h1 dir="auto">{{ $item['name'] ?? $item['title'] }}</h1>
@foreach ($item as $key => $value)
  @continue(in_array($key, ['id', 'name', 'title']) || $value === null || $value === [] || $value === '')
  <section class="card section">
    <h3>{{ ucfirst(str_replace('_', ' ', $key)) }}</h3>
    @if (! is_array($value))
      <div class="text" dir="auto">{{ $value }}</div>
    @else
      @foreach (array_is_list($value) && is_array($value[0]) ? $value : [$value] as $entry)
        <dl class="item">
          @foreach ($entry as $label => $v)
            <dt>{{ is_int($label) ? '' : ucfirst(str_replace('_', ' ', $label)) }}</dt>
            <dd dir="auto">{{ is_array($v) ? json_encode($v, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES) : ($v ?? 'None') }}</dd>
          @endforeach
        </dl>
      @endforeach
    @endif
  </section>
@endforeach
@endsection
